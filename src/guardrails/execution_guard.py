"""
Layer 4 — business logic guards run immediately before order submission
All checks must pass. First failure blocks the order
"""
from __future__ import annotations

from datetime import datetime

from src.guardrails.input_guard import GuardResult
from src.config import settings


class ExecutionGuard:
    def __init__(self, state_manager) -> None:
        self._state = state_manager

    def check_all(
        self,
        symbol: str,
        qty: float,
        side: str,
        estimated_value: float,
        portfolio_value: float,
    ) -> GuardResult:
        for check in (
            self._check_position_size(estimated_value, portfolio_value),
            self._check_velocity(),
            self._check_wash_trade(symbol, side),
        ):
            if not check.passed or check.action == "warn":
                return check
        return GuardResult.PASS()

    def check_duplicate(self, order: dict) -> GuardResult:
        if self._state.is_duplicate(order, settings.duplicate_window):
            return GuardResult.BLOCK(
                f"Duplicate: an identical {order['symbol']} order was placed in the last "
                f"{settings.duplicate_window}s."
            )
        return GuardResult.PASS()

    def check_exposure(
        self,
        order: dict,
        order_value: float,
        price: float,
        positions: list[dict],
        open_orders: list[dict],
        portfolio_value: float,
    ) -> GuardResult:
        """Cap the total holding in one symbol: positions + open buys + this order."""
        if order["side"] != "buy":
            return GuardResult.PASS()
        symbol = order["symbol"]
        held = sum(p["market_value"] for p in positions if p["symbol"] == symbol)
        pending = sum(
            (o["qty"] - o.get("filled_qty", 0)) * (o["limit_price"] or o["stop_price"] or price)
            for o in open_orders
            if o["symbol"] == symbol and o["side"] == "buy"
        )
        total = held + pending + order_value
        if total > portfolio_value * settings.max_position_pct:
            return GuardResult.BLOCK(
                f"{symbol} would reach ${total:,.2f} including open orders — above the "
                f"{settings.max_position_pct:.0%} per-symbol limit."
            )
        return GuardResult.PASS()

    def check_daily_loss(self, side: str, equity: float, last_equity: float) -> GuardResult:
        """Stop new buys after a bad day. Sells stay allowed so the user can cut risk."""
        pnl = equity / last_equity - 1 if last_equity > 0 else 0.0
        if side == "buy" and pnl < settings.daily_loss_limit:
            return GuardResult.BLOCK(
                f"Daily loss limit reached ({pnl:.1%}). "
                f"No new buy orders will be accepted until tomorrow."
            )
        return GuardResult.PASS()

    def check_circuit_breaker(self, side: str, spy_change: float) -> GuardResult:
        if side == "buy" and spy_change < settings.spy_drop_warning:
            return GuardResult.WARN(
                f"The market is having a bad day: SPY is down {abs(spy_change):.1%}."
            )
        return GuardResult.PASS()

    def _check_position_size(self, order_value: float, portfolio_value: float) -> GuardResult:
        if portfolio_value <= 0:
            return GuardResult.PASS()
        pct = order_value / portfolio_value
        if pct > settings.max_order_pct:
            max_allowed = portfolio_value * settings.max_order_pct
            return GuardResult.BLOCK(
                f"Order is {pct:.0%} of portfolio — exceeds the {settings.max_order_pct:.0%} "
                f"single-order limit. Max allowed: ${max_allowed:,.2f}."
            )
        return GuardResult.PASS()

    def _check_velocity(self) -> GuardResult:
        count = self._state.get_order_count_last_hour()
        if count >= settings.velocity_limit:
            return GuardResult.BLOCK(
                f"Velocity limit: {count} orders placed in the last hour "
                f"(max {settings.velocity_limit}). Try again later."
            )
        return GuardResult.PASS()

    def _check_wash_trade(self, symbol: str, side: str) -> GuardResult:
        last = self._state.get_last_trade(symbol)
        if last is None:
            return GuardResult.PASS()
        elapsed = (datetime.utcnow() - last["timestamp"]).total_seconds()
        opposite = "sell" if last["side"] == "buy" else "buy"
        if elapsed < settings.wash_trade_window and side.lower() == opposite:
            return GuardResult.WARN(
                f"Possible wash trade: you {'bought' if last['side'] == 'buy' else 'sold'} {symbol} "
                f"{elapsed:.0f} seconds ago."
            )
        return GuardResult.PASS()
