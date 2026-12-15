"""watchlist-mcp tools — price alerts, conditional orders, trade history."""
from __future__ import annotations

from typing import Literal

from fastmcp import FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.guardrails.tool_guard import validate_symbol
from src.state_manager import StateManager


def register(mcp: FastMCP, state: StateManager, client: AlpacaClient) -> None:

    @mcp.tool()
    def set_price_alert(
        symbol: str,
        price: float,
        condition: Literal["lt", "gt"],
        action: Literal["notify", "buy", "sell"] = "notify",
        qty: float | None = None,
        order_type: Literal["market", "limit"] = "market",
    ) -> dict:
        """
        Set a conditional price alert. Alerts are checked only while the app is open.
        A 'buy' or 'sell' alert does not trade by itself: when the price is
        reached, the user is asked to approve the order.

        Args:
            symbol: Ticker symbol
            price: Target price level
            condition: 'lt' (triggers when price drops below) | 'gt' (rises above)
            action: 'notify' (alert only) | 'buy' | 'sell' (ask the user, then place the order)
            qty: Shares to trade — required when action is 'buy' or 'sell'
            order_type: 'market' | 'limit' (limit at the target price)
        """
        sym_check = validate_symbol(symbol)
        if not sym_check.passed:
            return {"error": sym_check.message}
        if action in ("buy", "sell") and (qty is None or qty <= 0):
            return {"error": f"A positive qty is required when action is '{action}'."}

        try:
            current = client.get_quote(symbol.upper())["mid"]
        except Exception as e:
            return {"error": f"Alert not set, could not get a price for {symbol}: {e}"}

        alert_id = state.add_alert(
            symbol=symbol.upper(),
            condition=condition,
            price=price,
            action=action,
            qty=qty,
            order_type=order_type,
        )

        direction = "drops below" if condition == "lt" else "rises above"

        distance_pct = f"{abs(current - price) / current * 100:.1f}%"

        return {
            "alert_id": alert_id,
            "symbol": symbol.upper(),
            "condition": f"price {direction} ${price:.2f}",
            "action": action,
            "qty": qty,
            "current_price": current,
            "distance_from_trigger": distance_pct,
            "status": "active",
        }

    @mcp.tool()
    def get_active_alerts() -> list[dict]:
        """List all active (untriggered) price alerts."""
        return state.get_active_alerts()

    @mcp.tool()
    def check_alerts() -> list[dict]:
        """Used by the app: return alerts whose price was just reached and mark them done."""
        prices, error = {}, None
        for symbol in {a["symbol"] for a in state.get_active_alerts()}:
            try:
                prices[symbol] = client.get_quote(symbol)["mid"]
            except Exception as e:  # one bad ticker must not stop the other alerts
                error = e
        if error and not prices:
            raise error
        return state.claim_triggered(prices)

    @mcp.tool()
    def cancel_alert(alert_id: str) -> dict:
        """Cancel an active price alert by its ID."""
        return {"success": state.cancel_alert(alert_id), "alert_id": alert_id}

    @mcp.tool()
    def get_trade_history(limit: int = 20) -> list[dict]:
        """Get the most recent paper trades (newest last)."""
        return state.get_trade_history(limit)
