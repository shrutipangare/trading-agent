"""
Mock Alpaca client — returns realistic fake data so the agent can be demoed
without any API keys. Same interface as AlpacaClient.
"""
from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta

_ACCOUNT = {
    "equity": 101_432.20, "last_equity": 100_031.80, "cash": 97_036.70,
    "buying_power": 194_073.40, "portfolio_value": 101_432.20,
    "day_trade_count": 2, "pattern_day_trader": False,
}

_POSITIONS = [
    {"symbol": "TSLA", "qty": 15.0, "avg_entry_price": 235.50, "current_price": 248.20,
     "market_value": 3_723.00, "unrealized_pl": 190.50, "unrealized_plpc": 0.054, "side": "long"},
    {"symbol": "NVDA", "qty": 5.0, "avg_entry_price": 143.10, "current_price": 134.50,
     "market_value": 672.50, "unrealized_pl": -43.00, "unrealized_plpc": -0.060, "side": "long"},
]

_QUOTES: dict[str, dict] = {
    "AAPL": {"symbol": "AAPL", "bid": 212.80, "ask": 213.10, "mid": 212.95, "bid_size": 100, "ask_size": 200},
    "TSLA": {"symbol": "TSLA", "bid": 247.90, "ask": 248.50, "mid": 248.20, "bid_size": 50,  "ask_size": 75},
    "NVDA": {"symbol": "NVDA", "bid": 134.20, "ask": 134.80, "mid": 134.50, "bid_size": 200, "ask_size": 150},
    "MSFT": {"symbol": "MSFT", "bid": 421.30, "ask": 421.90, "mid": 421.60, "bid_size": 80,  "ask_size": 120},
    "SPY":  {"symbol": "SPY",  "bid": 589.50, "ask": 589.80, "mid": 589.65, "bid_size": 500, "ask_size": 400},
    "AMZN": {"symbol": "AMZN", "bid": 195.10, "ask": 195.60, "mid": 195.35, "bid_size": 90,  "ask_size": 110},
}

_NAMES = {"AAPL": "Apple", "TSLA": "Tesla", "NVDA": "Nvidia", "MSFT": "Microsoft", "SPY": "S&P 500 ETF", "AMZN": "Amazon"}


def _known(symbol: str) -> str:
    """The ticker for a ticker or company name. Refuses anything without sample data."""
    wanted = symbol.strip().upper()
    for ticker, name in _NAMES.items():
        if wanted in (ticker, name.upper()):
            return ticker
    raise ValueError(f"No sample data for {symbol}. This demo only has {', '.join(_NAMES)}.")


_NEWS: dict[str, list[dict]] = {
    "AAPL": [
        {"headline": "Apple reports record services revenue in Q2", "summary": "", "source": "Reuters", "created_at": "2025-05-22T10:00:00Z", "url": ""},
        {"headline": "iPhone demand remains strong in emerging markets", "summary": "", "source": "Bloomberg", "created_at": "2025-05-22T08:30:00Z", "url": ""},
        {"headline": "Apple Vision Pro sales disappoint analysts", "summary": "", "source": "WSJ", "created_at": "2025-05-21T16:00:00Z", "url": ""},
    ],
    "TSLA": [
        {"headline": "Tesla Cybertruck deliveries exceed Q2 expectations", "summary": "", "source": "Reuters", "created_at": "2025-05-22T09:00:00Z", "url": ""},
        {"headline": "Tesla FSD subscription growth slows amid competition", "summary": "", "source": "Bloomberg", "created_at": "2025-05-21T14:00:00Z", "url": ""},
    ],
    "NVDA": [
        {"headline": "Analyst cuts NVDA price target to $125 on valuation concerns", "summary": "", "source": "Morgan Stanley", "created_at": "2025-05-22T11:00:00Z", "url": ""},
        {"headline": "Nvidia faces increased competition in AI chip market", "summary": "", "source": "TechCrunch", "created_at": "2025-05-22T07:00:00Z", "url": ""},
    ],
    "MSFT": [
        {"headline": "Microsoft Azure revenue grows 33% year-over-year", "summary": "", "source": "CNBC", "created_at": "2025-05-22T10:30:00Z", "url": ""},
        {"headline": "Microsoft Copilot adoption accelerating across enterprise", "summary": "", "source": "Forbes", "created_at": "2025-05-22T09:15:00Z", "url": ""},
    ],
}


class MockAlpacaClient:
    def __init__(self) -> None:
        self._orders: list[dict] = []

    def get_account(self) -> dict:
        return _ACCOUNT

    def get_positions(self) -> list[dict]:
        return _POSITIONS

    def get_orders(self, status: str = "open") -> list[dict]:
        return [] if status == "closed" else list(self._orders)

    def place_order(self, symbol, qty, side, order_type="market",
                    limit_price=None, stop_price=None, time_in_force="day") -> dict:
        order = {
            "id": f"mock-{uuid.uuid4().hex[:8]}",
            "symbol": symbol.upper(), "qty": qty, "type": order_type,
            "side": side, "limit_price": limit_price, "stop_price": stop_price,
            "status": "accepted", "created_at": datetime.utcnow().isoformat(),
        }
        self._orders.append(order)
        return order

    def cancel_order(self, order_id: str) -> bool:
        before = len(self._orders)
        self._orders = [o for o in self._orders if o["id"] != order_id]
        return len(self._orders) < before

    def cancel_all_orders(self) -> int:
        count = len(self._orders)
        self._orders = []
        return count

    def get_quote(self, symbol: str) -> dict:
        ticker = _known(symbol)
        if ticker != symbol.upper():
            raise ValueError(f"{symbol} is a company name. Use its ticker, {ticker}.")
        return _QUOTES[ticker]

    def get_daily_change(self, symbol: str) -> float:
        return 0.004

    def get_bars(self, symbol: str, timeframe: str = "1Day", days: int = 30) -> list[dict]:
        base = self.get_quote(symbol)["mid"]
        bars = []
        for i in range(days):
            ts = (datetime.now() - timedelta(days=days - i)).isoformat()
            pct = random.uniform(-0.025, 0.025)
            o = round(base * (1 + pct), 2)
            h = round(o * (1 + random.uniform(0, 0.015)), 2)
            l = round(o * (1 - random.uniform(0, 0.015)), 2)
            c = round(random.uniform(l, h), 2)
            bars.append({"t": ts, "o": o, "h": h, "l": l, "c": c, "v": random.randint(1_000_000, 8_000_000)})
            base = c
        return bars

    def get_news(self, symbol: str, hours: int = 24) -> list[dict]:
        return _NEWS.get(symbol.upper(), [
            {"headline": f"No recent news available for {symbol}.",
             "summary": "", "source": "mock", "created_at": datetime.utcnow().isoformat(), "url": ""}
        ])

    def get_asset(self, symbol: str) -> dict:
        ticker = _known(symbol)
        return {"symbol": ticker, "name": _NAMES[ticker], "tradable": True,
                "shortable": True, "fractionable": True, "status": "active"}

    def get_market_clock(self) -> dict:
        now = datetime.now()
        is_open = 9 <= now.hour < 16 and now.weekday() < 5
        return {"is_open": is_open, "next_open": "2025-05-23T09:30:00-04:00",
                "next_close": "2025-05-22T16:00:00-04:00", "timestamp": now.isoformat()}

    def get_portfolio_history(self, period: str = "1W") -> dict:
        days = {"1D": 1, "1W": 7, "1M": 30, "3M": 90}.get(period, 7)
        base = 100_000.0
        equity = []
        for _ in range(days):
            base *= (1 + random.uniform(-0.008, 0.012))
            equity.append(round(base, 2))
        return {
            "equity": equity,
            "profit_loss": [round(e - 100_000, 2) for e in equity],
            "profit_loss_pct": [round((e - 100_000) / 100_000, 4) for e in equity],
            "timestamps": list(range(days)),
            "base_value": 100_000.0,
        }
