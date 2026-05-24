"""
FinBERT promoted from a training script to a production-grade callable service

Design decisions:
  - Singleton instance: model loaded once, reused across all MCP tool calls
  - Lazy loading: model not loaded at import time — only on first inference request
  - Double-checked locking: thread-safe singleton under concurrent tool calls
  - Device auto-detection: CUDA > Apple MPS > CPU, no manual config needed
  - Batch inference: processes up to BATCH_SIZE headlines at once to avoid OOM
  - Normalized score: positive_prob - negative_prob maps to [-1.0, +1.0]
  - Redis cache: results keyed on sha256(text), TTL 1h, graceful degradation
    Partial-hit pattern: only cache-miss texts go to GPU; hits are served instantly.
  - The MCP tool wrapper in src/tools/sentiment.py is the public interface
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

log = logging.getLogger(__name__)


@dataclass
class SentimentResult:
    label: str        # "positive" | "negative" | "neutral"
    score: float      # -1.0 (very bearish) → +1.0 (very bullish)
    positive: float   # raw probability
    negative: float   # raw probability
    neutral: float    # raw probability
    text_preview: str # first 80 chars of input text


class FinBERTService:
    MODEL_ID = "ProsusAI/finbert"
    LABELS = ["positive", "negative", "neutral"]
    MAX_LENGTH = 512
    BATCH_SIZE = 16

    def __init__(self) -> None:
        self._tokenizer: AutoTokenizer | None = None
        self._model: AutoModelForSequenceClassification | None = None
        self._device: torch.device | None = None
        self._lock = threading.Lock()
        self._loaded = False

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def _detect_device(self) -> torch.device:
        if torch.cuda.is_available():
            return torch.device("cuda")
        if torch.backends.mps.is_available():
            return torch.device("mps")
        return torch.device("cpu")

    def load(self) -> None:
        """Lazy-load with double-checked locking. Safe to call repeatedly"""
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            self._device = self._detect_device()
            self._tokenizer = AutoTokenizer.from_pretrained(self.MODEL_ID)
            self._model = AutoModelForSequenceClassification.from_pretrained(
                self.MODEL_ID
            )
            self._model.to(self._device)
            self._model.eval()
            self._loaded = True

    # ── Inference ─────────────────────────────────────────────────────────────

    def analyze(self, texts: list[str]) -> list[SentimentResult]:
        """
        Run FinBERT inference with Redis cache.

        Partial-hit pattern:
          1. Bulk-fetch all texts from Redis in one round-trip.
          2. Collect misses — texts not in cache.
          3. Run FinBERT only on misses (batched).
          4. Write new results back to cache via pipeline.
          5. Return results in original input order.

        If Redis is unavailable the cache returns empty dicts and
        every text goes through inference — no behaviour change.
        """
        self.load()

        from src.cache.redis_cache import get_cache  # deferred — avoids circular import
        cache = get_cache()

        # Step 1 — bulk cache lookup
        cached = cache.get_many(texts)
        hits = sum(1 for t in texts if t in cached)
        misses_texts = [t for t in texts if t not in cached]

        if hits:
            log.debug("SentimentCache: %d hits, %d misses (total %d)", hits, len(misses_texts), len(texts))

        # Step 2 — inference only on misses
        inferred: dict[str, SentimentResult] = {}
        if misses_texts:
            fresh: list[SentimentResult] = []
            for i in range(0, len(misses_texts), self.BATCH_SIZE):
                fresh.extend(self._infer_batch(misses_texts[i : i + self.BATCH_SIZE]))
            inferred = dict(zip(misses_texts, fresh))

            # Step 3 — write misses back to cache
            cache.set_many(list(inferred.items()))

        # Step 4 — reassemble in original order
        combined = {**cached, **inferred}
        return [combined[t] for t in texts]

    def _infer_batch(self, texts: list[str]) -> list[SentimentResult]:
        inputs = self._tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=self.MAX_LENGTH,
            return_tensors="pt",
        ).to(self._device)

        with torch.no_grad():
            probs = torch.softmax(
                self._model(**inputs).logits, dim=-1
            ).cpu()

        results = []
        for idx, prob in enumerate(probs):
            pos, neg, neu = prob[0].item(), prob[1].item(), prob[2].item()
            results.append(
                SentimentResult(
                    label=self.LABELS[prob.argmax().item()],
                    score=round(pos - neg, 4),
                    positive=round(pos, 4),
                    negative=round(neg, 4),
                    neutral=round(neu, 4),
                    text_preview=texts[idx][:80],
                )
            )
        return results

    def aggregate(self, results: list[SentimentResult]) -> dict:
        """Aggregate per-headline scores into a single symbol-level signal"""
        if not results:
            return {"label": "neutral", "score": 0.0, "sample_size": 0}

        avg = sum(r.score for r in results) / len(results)
        label = "bullish" if avg > 0.15 else "bearish" if avg < -0.15 else "neutral"

        return {
            "label": label,
            "score": round(avg, 4),
            "sample_size": len(results),
            "breakdown": {
                "positive": sum(1 for r in results if r.label == "positive"),
                "negative": sum(1 for r in results if r.label == "negative"),
                "neutral":  sum(1 for r in results if r.label == "neutral"),
            },
        }

    @property
    def device_name(self) -> str:
        return str(self._device) if self._device else "not loaded"

    @property
    def is_loaded(self) -> bool:
        return self._loaded


# Module-level singleton — one model instance per process
_instance: FinBERTService | None = None
_instance_lock = threading.Lock()


def get_finbert() -> FinBERTService:
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = FinBERTService()
    return _instance
