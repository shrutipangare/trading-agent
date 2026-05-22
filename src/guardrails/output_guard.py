"""Layer 5 — validate order confirmations and monitor post-trade exposure."""
from __future__ import annotations

from src.guardrails.input_guard import GuardResult


def validate_confirmation(order: dict) -> GuardResult:
    if not order.get("id"):
        return GuardResult.BLOCK("Order submission failed: no order ID returned by broker.")
    if order.get("status") in ("rejected", "canceled"):
        return GuardResult.BLOCK(
            f"Order was {order['status']} by broker. Raw response: {order}"
        )
    return GuardResult.PASS()


def check_post_trade_exposure(
    new_position_value: float,
    portfolio_value: float,
    symbol: str,
) -> GuardResult:
    if portfolio_value <= 0:
        return GuardResult.PASS()
    exposure = new_position_value / portfolio_value
    if exposure > 0.40:
        return GuardResult.WARN(
            f"Post-trade alert: {symbol} now represents {exposure:.0%} of your portfolio. "
            f"Consider diversifying to reduce concentration risk."
        )
    return GuardResult.PASS()
