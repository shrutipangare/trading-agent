"""
FastMCP server — registers all tools and exposes them via stdio transport.
Run directly:  uv run python -m src.server [--mock]
"""
from __future__ import annotations

import sys

from fastmcp import FastMCP

from src.state_manager import StateManager
from src.guardrails.guard_registry import GuardRegistry
from src.tools import trading, market_data, sentiment, watchlist


def create_server(mock: bool = False) -> FastMCP:
    mcp = FastMCP("trading-agent")

    if mock:
        from mock.mock_provider import MockAlpacaClient
        client = MockAlpacaClient()
    else:
        from src.clients.alpaca_client import AlpacaClient
        client = AlpacaClient()

    state = StateManager()
    guards = GuardRegistry(state)

    trading.register(mcp, client, state, guards)
    market_data.register(mcp, client, guards)
    sentiment.register(mcp, client, guards)
    watchlist.register(mcp, state, client)

    return mcp


def main() -> None:
    mock = "--mock" in sys.argv
    server = create_server(mock=mock)
    server.run()


if __name__ == "__main__":
    main()
