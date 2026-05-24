"""
Redis-backed sentiment cache for FinBERT results.

Design decisions:
  - Graceful degradation: if Redis is unavailable (local dev, no docker),
    every method is a silent no-op — inference runs normally, nothing breaks.
  - Key scheme: finbert:{sha256(text)} — content-addressed, collision-free,
    identical headlines across symbols share the same cache entry.
  - TTL: 1 hour — news sentiment doesn't change meaningfully within a session,
    but stale data beyond an hour could mislead trading decisions.
  - Partial-hit pattern: caller checks per-text, only sends cache misses to
    FinBERT, so a batch of 10 headlines where 8 are warm costs 2 inferences.
  - No hard dependency: redis is imported inside __init__ so the rest of the
    app imports cleanly even if the package is somehow absent.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import logging

from src.config import settings

log = logging.getLogger(__name__)

# Sentinel — distinguishes "not cached" from a cached neutral result
_MISS = object()


class SentimentCache:
    """
    Thin Redis wrapper around FinBERT SentimentResult objects.

    All public methods swallow every exception so callers never need
    try/except — a cache failure is always a miss, never a crash.
    """

    TTL = 3600  # seconds — 1 hour

    def __init__(self) -> None:
        self._client = None
        self._enabled = False
        self._connect()

    def _connect(self) -> None:
        try:
            import redis  # optional at module level

            client = redis.Redis.from_url(
                settings.redis_url,
                socket_connect_timeout=1,   # fail fast in dev
                socket_timeout=0.5,
                decode_responses=True,
            )
            client.ping()                   # verify connection on startup
            self._client = client
            self._enabled = True
            log.info("SentimentCache connected to Redis at %s", settings.redis_url)
        except Exception as exc:
            log.info(
                "SentimentCache: Redis unavailable (%s) — running without cache",
                exc,
            )

    # ── Key ───────────────────────────────────────────────────────────────────

    @staticmethod
    def _key(text: str) -> str:
        digest = hashlib.sha256(text.encode()).hexdigest()
        return f"finbert:{digest}"

    # ── Public API ────────────────────────────────────────────────────────────

    def get(self, text: str):
        """
        Return a cached SentimentResult for *text*, or None on miss/error.
        Import is deferred to avoid a circular import with finbert.py.
        """
        if not self._enabled:
            return None
        try:
            raw = self._client.get(self._key(text))
            if raw is None:
                return None
            from src.models.finbert import SentimentResult  # deferred
            return SentimentResult(**json.loads(raw))
        except Exception:
            return None

    def set(self, text: str, result) -> None:
        """Store a SentimentResult under *text* with a 1-hour TTL."""
        if not self._enabled:
            return
        try:
            self._client.setex(
                self._key(text),
                self.TTL,
                json.dumps(dataclasses.asdict(result)),
            )
        except Exception:
            pass

    def get_many(self, texts: list[str]) -> dict[str, object]:
        """
        Bulk-get cached results.
        Returns {text: SentimentResult} for every cache hit.
        Texts not present in the dict are cache misses.
        """
        if not self._enabled or not texts:
            return {}

        hits: dict[str, object] = {}
        try:
            from src.models.finbert import SentimentResult  # deferred
            keys = [self._key(t) for t in texts]
            values = self._client.mget(keys)
            for text, raw in zip(texts, values):
                if raw is not None:
                    try:
                        hits[text] = SentimentResult(**json.loads(raw))
                    except Exception:
                        pass
        except Exception:
            pass
        return hits

    def set_many(self, pairs: list[tuple[str, object]]) -> None:
        """Bulk-store (text, SentimentResult) pairs."""
        if not self._enabled or not pairs:
            return
        try:
            pipe = self._client.pipeline()
            for text, result in pairs:
                pipe.setex(
                    self._key(text),
                    self.TTL,
                    json.dumps(dataclasses.asdict(result)),
                )
            pipe.execute()
        except Exception:
            pass

    @property
    def enabled(self) -> bool:
        return self._enabled


# Module-level singleton — one connection per process, shared across tool calls
_cache_instance: SentimentCache | None = None
_cache_lock = __import__("threading").Lock()


def get_cache() -> SentimentCache:
    global _cache_instance
    if _cache_instance is None:
        with _cache_lock:
            if _cache_instance is None:
                _cache_instance = SentimentCache()
    return _cache_instance
