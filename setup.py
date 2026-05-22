#!/usr/bin/env python
"""
One-time setup check — run this after `uv sync` to verify all connections.
Usage: uv run python setup.py
"""
from __future__ import annotations


def check_anthropic() -> None:
    print("Checking Anthropic API...")
    try:
        import anthropic
        from src.config import settings
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
        client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=5,
            messages=[{"role": "user", "content": "hi"}],
        )
        print("  ✓ Connected")
    except Exception as e:
        print(f"  ✗ {e}")
        print("    Check ANTHROPIC_API_KEY in .env")


def check_alpaca() -> None:
    print("Checking Alpaca Paper Trading API...")
    try:
        from src.clients.alpaca_client import AlpacaClient
        client = AlpacaClient()
        acct = client.get_account()
        print(f"  ✓ Connected — portfolio: ${acct['portfolio_value']:,.2f}")
        clock = client.get_market_clock()
        print(f"  ✓ Market: {'OPEN' if clock['is_open'] else 'CLOSED'}")
    except Exception as e:
        print(f"  ✗ {e}")
        print("    Check ALPACA_API_KEY and ALPACA_SECRET_KEY in .env")


def check_finbert() -> None:
    print("Checking FinBERT model (first run downloads ~430 MB)...")
    try:
        from src.models.finbert import get_finbert
        fb = get_finbert()
        fb.load()
        result = fb.analyze(["Apple reports record quarterly revenue"])
        print(f"  ✓ Loaded on {fb.device_name}")
        print(f"  ✓ Test inference: '{result[0].label}' (score {result[0].score:+.3f})")
    except Exception as e:
        print(f"  ✗ {e}")


if __name__ == "__main__":
    print("=" * 50)
    print("TradingAgent — Setup Check")
    print("=" * 50)
    check_anthropic()
    check_alpaca()
    check_finbert()
    print()
    print("All good? Run the agent:")
    print("  uv run python -m agent.cli_agent --mock   # no keys needed")
    print("  uv run python -m agent.cli_agent           # live paper trading")
