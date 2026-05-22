"""watchlist-mcp tools — price alerts, conditional orders, trade history."""
from __future__ import annotations

from fastmcp import FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.state_manager import StateManager


def register(mcp: FastMCP, state: StateManager, client: AlpacaClient) -> None:

    @mcp.tool()
    def set_price_alert(
        symbol: str,
        price: float,
        condition: str,
        action: str = "notify",
        qty: float | None = None,
        order_type: str = "market",
    ) -> dict:
        """
        Set a conditional price alert.

        Args:
            symbol: Ticker symbol
            price: Target price level
            condition: 'lt' (triggers when price drops below) | 'gt' (rises above)
            action: 'notify' (alert only) | 'buy' | 'sell' (auto-execute)
            qty: Shares to trade — required when action is 'buy' or 'sell'
            order_type: 'market' | 'limit'
        """
        if action in ("buy", "sell") and qty is None:
            return {"error": f"qty is required when action is '{action}'."}

        alert_id = state.add_alert(
            symbol=symbol.upper(),
            condition=condition,
            price=price,
            action=action,
            qty=qty,
            order_type=order_type,
        )

        direction = "drops below" if condition == "lt" else "rises above"

        try:
            current = client.get_quote(symbol.upper())["mid"]
            distance_pct = f"{abs(current - price) / current * 100:.1f}%"
        except Exception:
            current = None
            distance_pct = None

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
    def cancel_alert(alert_id: str) -> dict:
        """Cancel an active price alert by its ID."""
        return {"success": state.cancel_alert(alert_id), "alert_id": alert_id}

    @mcp.tool()
    def get_trade_history(limit: int = 20) -> list[dict]:
        """Get the most recent paper trades (newest last)."""
        return state.get_trade_history(limit)
