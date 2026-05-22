"""market-data-mcp tools — quotes, bars, news, movers, market status."""
from __future__ import annotations

from fastmcp import FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.guardrails.guard_registry import GuardRegistry


def register(mcp: FastMCP, client: AlpacaClient, guards: GuardRegistry) -> None:

    @mcp.tool()
    def get_quote(symbol: str) -> dict:
        """Get live bid / ask / mid price for a ticker."""
        check = guards.validate_symbol(symbol)
        if not check.passed:
            return {"error": check.message}
        return client.get_quote(symbol.upper())

    @mcp.tool()
    def get_bars(symbol: str, timeframe: str = "1Day", days: int = 30) -> list[dict]:
        """
        Get OHLCV price bars.
        timeframe: '1Min' | '5Min' | '1Hour' | '1Day'
        days: history window in days
        """
        return client.get_bars(symbol.upper(), timeframe, days)

    @mcp.tool()
    def get_news(symbol: str, hours: int = 24) -> list[dict]:
        """
        Get recent news headlines for a symbol.
        Headlines are sanitized to remove prompt-injection patterns.
        """
        raw = client.get_news(symbol.upper(), hours)
        return guards.sanitize_news(raw)

    @mcp.tool()
    def get_market_status() -> dict:
        """Check if the market is currently open and when it next opens or closes."""
        return client.get_market_clock()

    @mcp.tool()
    def search_symbol(query: str) -> dict:
        """
        Resolve a company name to its ticker symbol.
        e.g. 'Apple' -> 'AAPL', 'Tesla' -> 'TSLA'
        """
        try:
            asset = client.get_asset(query.upper())
            return {"symbol": asset["symbol"], "name": asset["name"], "found": True}
        except Exception:
            return {
                "found": False,
                "query": query,
                "suggestion": "Try the exact ticker (e.g. AAPL, TSLA, NVDA, MSFT).",
            }
