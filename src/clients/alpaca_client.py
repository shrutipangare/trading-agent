"""
Thin wrapper around alpaca-py for trading and market data
One class, clean interface — all MCP tools call through here
"""
from __future__ import annotations

from datetime import datetime, timedelta

from alpaca.data.historical import NewsClient, StockHistoricalDataClient
from alpaca.data.requests import NewsRequest, StockBarsRequest, StockLatestQuoteRequest, StockSnapshotRequest
from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
from alpaca.trading.client import TradingClient
from alpaca.trading.enums import OrderSide, TimeInForce
from alpaca.trading.requests import (
    GetOrdersRequest,
    LimitOrderRequest,
    MarketOrderRequest,
    StopLimitOrderRequest,
    StopOrderRequest,
)

from src.config import settings


class AlpacaClient:
    def __init__(self) -> None:
        self.trading = TradingClient(
            settings.alpaca_api_key,
            settings.alpaca_secret_key,
            paper=True,
        )
        self.data = StockHistoricalDataClient(
            settings.alpaca_api_key,
            settings.alpaca_secret_key,
        )
        self.news = NewsClient(
            settings.alpaca_api_key,
            settings.alpaca_secret_key,
        )

    # ── Account ───────────────────────────────────────────────────────────────

    def get_account(self) -> dict:
        a = self.trading.get_account()
        return {
            "equity": float(a.equity),
            "last_equity": float(a.last_equity),  # at the previous market close
            "cash": float(a.cash),
            "buying_power": float(a.buying_power),
            "portfolio_value": float(a.portfolio_value),
            "day_trade_count": a.daytrade_count,
            "pattern_day_trader": a.pattern_day_trader,
        }

    # ── Positions ─────────────────────────────────────────────────────────────

    def get_positions(self) -> list[dict]:
        return [
            {
                "symbol": p.symbol,
                "qty": float(p.qty),
                "avg_entry_price": float(p.avg_entry_price),
                "current_price": float(p.current_price),
                "market_value": float(p.market_value),
                "unrealized_pl": float(p.unrealized_pl),
                "unrealized_plpc": round(float(p.unrealized_plpc), 4),
                "side": p.side.value,
            }
            for p in self.trading.get_all_positions()
        ]

    # ── Orders ────────────────────────────────────────────────────────────────

    def get_orders(self, status: str = "open") -> list[dict]:
        orders = self.trading.get_orders(GetOrdersRequest(status=status, limit=50))
        return [
            {
                "id": str(o.id),
                "symbol": o.symbol,
                "qty": float(o.qty or 0),
                "filled_qty": float(o.filled_qty or 0),
                "type": o.type.value,
                "side": o.side.value,
                "limit_price": float(o.limit_price) if o.limit_price else None,
                "stop_price": float(o.stop_price) if o.stop_price else None,
                "status": o.status.value,
                "time_in_force": o.time_in_force.value,
                "created_at": str(o.created_at),
            }
            for o in orders
        ]

    def place_order(
        self,
        symbol: str,
        qty: float,
        side: str,
        order_type: str = "market",
        limit_price: float | None = None,
        stop_price: float | None = None,
        time_in_force: str = "day",
    ) -> dict:
        order_side = OrderSide.BUY if side.lower() == "buy" else OrderSide.SELL
        tif = TimeInForce(time_in_force.lower())

        match order_type:
            case "market":
                req = MarketOrderRequest(symbol=symbol, qty=qty, side=order_side, time_in_force=tif)
            case "limit":
                req = LimitOrderRequest(symbol=symbol, qty=qty, side=order_side, time_in_force=tif, limit_price=limit_price)
            case "stop":
                req = StopOrderRequest(symbol=symbol, qty=qty, side=order_side, time_in_force=tif, stop_price=stop_price)
            case "stop_limit":
                req = StopLimitOrderRequest(symbol=symbol, qty=qty, side=order_side, time_in_force=tif, limit_price=limit_price, stop_price=stop_price)
            case _:
                raise ValueError(f"Unknown order type: {order_type}")

        o = self.trading.submit_order(req)
        return {
            "id": str(o.id),
            "symbol": o.symbol,
            "qty": float(o.qty or 0),
            "type": o.type.value,
            "side": o.side.value,
            "limit_price": float(o.limit_price) if o.limit_price else None,
            "stop_price": float(o.stop_price) if o.stop_price else None,
            "status": o.status.value,
            "created_at": str(o.created_at),
        }

    def cancel_order(self, order_id: str) -> bool:
        try:
            self.trading.cancel_order_by_id(order_id)
            return True
        except Exception:
            return False

    def cancel_all_orders(self) -> int:
        cancelled = self.trading.cancel_orders()
        return len(cancelled) if cancelled else 0

    # ── Market Data ───────────────────────────────────────────────────────────

    def get_quote(self, symbol: str) -> dict:
        q = self.data.get_stock_latest_quote(StockLatestQuoteRequest(symbol_or_symbols=symbol))[symbol]
        bid, ask = float(q.bid_price), float(q.ask_price)
        return {
            "symbol": symbol,
            "bid": bid,
            "ask": ask,
            "mid": round((bid + ask) / 2, 4) if bid and ask else bid or ask,  # a side can be 0 after hours
            "bid_size": int(q.bid_size),
            "ask_size": int(q.ask_size),
        }

    def get_daily_change(self, symbol: str) -> float:
        """Change since the previous close, e.g. -0.02 for down 2%."""
        s = self.data.get_stock_snapshot(StockSnapshotRequest(symbol_or_symbols=symbol))[symbol]
        return float(s.daily_bar.close) / float(s.previous_daily_bar.close) - 1

    def get_bars(self, symbol: str, timeframe: str = "1Day", days: int = 30) -> list[dict]:
        tf_map = {
            "1Min":  TimeFrame(1, TimeFrameUnit.Minute),
            "5Min":  TimeFrame(5, TimeFrameUnit.Minute),
            "1Hour": TimeFrame(1, TimeFrameUnit.Hour),
            "1Day":  TimeFrame(1, TimeFrameUnit.Day),
        }
        bars = self.data.get_stock_bars(
            StockBarsRequest(
                symbol_or_symbols=symbol,
                timeframe=tf_map.get(timeframe, TimeFrame(1, TimeFrameUnit.Day)),
                start=datetime.now() - timedelta(days=days),
            )
        )[symbol]
        return [{"t": str(b.timestamp), "o": float(b.open), "h": float(b.high), "l": float(b.low), "c": float(b.close), "v": int(b.volume)} for b in bars]

    def get_news(self, symbol: str, hours: int = 24) -> list[dict]:
        articles = self.news.get_news(
            NewsRequest(symbols=symbol, start=datetime.now() - timedelta(hours=hours), limit=20)
        )
        news_list = articles.news if hasattr(articles, "news") else articles
        return [
            {
                "headline": a.headline,
                "summary": a.summary or "",
                "source": a.source,
                "created_at": str(a.created_at),
                "url": a.url or "",
            }
            for a in news_list
        ]

    def get_asset(self, symbol: str) -> dict:
        a = self.trading.get_asset(symbol)
        return {"symbol": a.symbol, "name": a.name, "tradable": a.tradable, "shortable": a.shortable, "fractionable": a.fractionable, "status": a.status.value}

    def get_market_clock(self) -> dict:
        c = self.trading.get_clock()
        return {"is_open": c.is_open, "next_open": str(c.next_open), "next_close": str(c.next_close), "timestamp": str(c.timestamp)}

    def get_portfolio_history(self, period: str = "1W") -> dict:
        h = self.trading.get_portfolio_history(period=period)
        return {
            "equity": [float(e) if e else 0 for e in h.equity],
            "profit_loss": [float(p) if p else 0 for p in h.profit_loss],
            "profit_loss_pct": [float(p) if p else 0 for p in h.profit_loss_pct],
            "timestamps": h.timestamp,
            "base_value": float(h.base_value),
        }
