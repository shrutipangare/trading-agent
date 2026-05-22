"""
Layer 4 — business logic guards run immediately before order submission.
All checks must pass. First failure blocks the order.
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
            self._check_daily_loss(),
            self._check_velocity(),
            self._check_wash_trade(symbol, side),
            self._check_circuit_breaker(),
        ):
            if not check.passed or check.action == "warn":
                return check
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

    def _check_daily_loss(self) -> GuardResult:
        pnl = self._state.get_daily_pnl_pct()
        if pnl < settings.daily_loss_limit:
            return GuardResult.BLOCK(
                f"Daily loss limit reached ({pnl:.1%}). "
                f"No new buy orders will be accepted until tomorrow."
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
                f"Possible wash trade: you {last['side']} {symbol} "
                f"{elapsed:.0f}s ago. Confirm to proceed anyway?"
            )
        return GuardResult.PASS()

    def _check_circuit_breaker(self) -> GuardResult:
        spy_change = self._state.get_spy_daily_change()
        if spy_change is not None and spy_change < -0.05:
            return GuardResult.WARN(
                f"Circuit breaker: SPY is down {spy_change:.1%} today — "
                f"market is volatile. Confirm to proceed with new buy?"
            )
        return GuardResult.PASS()
