"""
sentiment-mcp — FinBERT promoted to a production-grade callable MCP service.

The key architectural move: FinBERT is no longer a standalone training script.
It is a singleton service loaded once per process, exposed as 3 MCP tools,
and callable by any MCP-compatible AI client — not just this agent.
"""
from __future__ import annotations

from fastmcp import FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.guardrails.guard_registry import GuardRegistry
from src.models.finbert import get_finbert

_MARKET_MOOD_SYMBOLS = [
    "AAPL", "MSFT", "NVDA", "GOOGL", "META",
    "AMZN", "TSLA", "JPM", "SPY", "QQQ",
]


def register(mcp: FastMCP, client: AlpacaClient, guards: GuardRegistry) -> None:
    finbert = get_finbert()

    @mcp.tool()
    def get_sentiment(symbol: str, hours: int = 4) -> dict:
        """
        Analyze news sentiment for a symbol using FinBERT.

        Returns a composite score from -1.0 (very bearish) to +1.0 (very bullish),
        plus the top 3 headlines driving the signal.

        Args:
            symbol: Ticker symbol
            hours: News lookback window (default: 4 hours)
        """
        check = guards.validate_symbol(symbol)
        if not check.passed:
            return {"error": check.message}

        news = guards.sanitize_news(client.get_news(symbol.upper(), hours))
        if not news:
            return {
                "symbol": symbol.upper(),
                "score": 0.0,
                "label": "neutral",
                "sample_size": 0,
                "note": f"No news found for {symbol} in the last {hours}h.",
            }

        texts = [n["headline"] for n in news if n.get("headline")]
        results = finbert.analyze(texts)
        aggregate = finbert.aggregate(results)

        top_drivers = sorted(
            zip(texts, results),
            key=lambda x: abs(x[1].score),
            reverse=True,
        )[:3]

        return {
            "symbol": symbol.upper(),
            **aggregate,
            "hours_analyzed": hours,
            "top_drivers": [
                {"headline": t[:120], "sentiment": r.label, "score": r.score}
                for t, r in top_drivers
            ],
            "model": finbert.MODEL_ID,
            "device": finbert.device_name,
        }

    @mcp.tool()
    def get_market_mood() -> dict:
        """
        Aggregate FinBERT sentiment across the top 10 symbols to gauge
        overall market mood.
        """
        scores: dict[str, float] = {}
        for sym in _MARKET_MOOD_SYMBOLS:
            try:
                news = guards.sanitize_news(client.get_news(sym, hours=4))
                if news:
                    texts = [n["headline"] for n in news if n.get("headline")]
                    results = finbert.analyze(texts)
                    scores[sym] = finbert.aggregate(results)["score"]
            except Exception:
                pass

        if not scores:
            return {"label": "neutral", "score": 0.0, "coverage": 0}

        avg = sum(scores.values()) / len(scores)
        return {
            "label": "bullish" if avg > 0.1 else "bearish" if avg < -0.1 else "neutral",
            "score": round(avg, 4),
            "coverage": len(scores),
            "bullish_count": sum(1 for s in scores.values() if s > 0.15),
            "bearish_count": sum(1 for s in scores.values() if s < -0.15),
            "by_symbol": {k: round(v, 3) for k, v in sorted(scores.items(), key=lambda x: x[1], reverse=True)},
        }

    @mcp.tool()
    def explain_sentiment(symbol: str) -> dict:
        """
        Return the top 5 headlines driving sentiment for a symbol,
        with per-headline FinBERT scores and sources.
        """
        check = guards.validate_symbol(symbol)
        if not check.passed:
            return {"error": check.message}

        news = guards.sanitize_news(client.get_news(symbol.upper(), hours=8))
        if not news:
            return {"symbol": symbol.upper(), "headlines": [], "note": "No recent news."}

        texts = [n["headline"] for n in news[:20] if n.get("headline")]
        results = finbert.analyze(texts)

        ranked = sorted(
            zip(texts, results, news[:20]),
            key=lambda x: abs(x[1].score),
            reverse=True,
        )[:5]

        return {
            "symbol": symbol.upper(),
            "headlines": [
                {
                    "headline": text,
                    "label": r.label,
                    "score": r.score,
                    "source": item.get("source", ""),
                    "published": item.get("created_at", ""),
                }
                for text, r, item in ranked
            ],
        }
