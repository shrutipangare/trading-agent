"""Layer 3 — validate tool call parameters before any MCP tool executes."""
from __future__ import annotations

from src.guardrails.input_guard import GuardResult


def validate_symbol(symbol: str) -> GuardResult:
    if not symbol or not symbol.replace(".", "").isalpha() or len(symbol) > 5:
        return GuardResult.BLOCK(f"'{symbol}' is not a valid ticker symbol.")
    return GuardResult.PASS()


def validate_order_params(
    symbol: str,
    qty: float,
    side: str,
    order_type: str,
    limit_price: float | None,
    stop_price: float | None,
    current_price: float | None = None,
) -> GuardResult:
    sym_check = validate_symbol(symbol)
    if not sym_check.passed:
        return sym_check

    if qty <= 0:
        return GuardResult.BLOCK(f"Quantity must be positive, got {qty}.")

    if qty > 10_000:
        return GuardResult.BLOCK(f"Quantity {qty} exceeds the single-order maximum of 10,000 shares.")

    if side.lower() not in ("buy", "sell"):
        return GuardResult.BLOCK(f"Side must be 'buy' or 'sell', got '{side}'.")

    if order_type in ("limit", "stop_limit") and limit_price is None:
        return GuardResult.BLOCK(f"Order type '{order_type}' requires a limit_price.")

    if order_type in ("stop", "stop_limit") and stop_price is None:
        return GuardResult.BLOCK(f"Order type '{order_type}' requires a stop_price.")

    # Sanity check: price wildly off market is likely a model hallucination
    check_price = limit_price or stop_price
    if check_price and current_price and current_price > 0:
        ratio = check_price / current_price
        if ratio > 2.0 or ratio < 0.3:
            return GuardResult.WARN(
                f"Order price ${check_price:.2f} is far from current market "
                f"${current_price:.2f} — please double-check before confirming."
            )

    return GuardResult.PASS()
