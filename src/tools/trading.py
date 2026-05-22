"""
alpaca-trading-mcp tools — account, positions, orders.
The confirm=False / confirm=True pattern enforces a mandatory preview step
before any order reaches the broker, mirroring uber-mcp's safety design.
"""
from __future__ import annotations

from fastmcp import FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.guardrails.guard_registry import GuardRegistry
from src.state_manager import StateManager


def register(mcp: FastMCP, client: AlpacaClient, state: StateManager, guards: GuardRegistry) -> None:

    @mcp.tool()
    def get_account() -> dict:
        """Get account info: equity, cash, buying power, day trade count."""
        return client.get_account()

    @mcp.tool()
    def get_positions() -> list[dict]:
        """Get all open positions with entry price, current price, and unrealized P&L."""
        return client.get_positions()

    @mcp.tool()
    def get_orders(status: str = "open") -> list[dict]:
        """
        Get orders by status.
        status: 'open' | 'closed' | 'all'
        """
        return client.get_orders(status)

    @mcp.tool()
    def place_order(
        symbol: str,
        qty: float,
        side: str,
        order_type: str = "market",
        limit_price: float | None = None,
        stop_price: float | None = None,
        time_in_force: str = "day",
        confirm: bool = False,
    ) -> dict:
        """
        Place a paper trading order.

        ALWAYS call with confirm=False first to show the user a preview.
        Only set confirm=True after the user explicitly says yes/confirm.

        Args:
            symbol: Ticker (e.g. 'AAPL')
            qty: Number of shares
            side: 'buy' or 'sell'
            order_type: 'market' | 'limit' | 'stop' | 'stop_limit'
            limit_price: Required for limit / stop_limit
            stop_price: Required for stop / stop_limit
            time_in_force: 'day' (cancels at close) | 'gtc' (good till cancelled)
            confirm: False = preview only, True = execute
        """
        # Layer 3 — validate params
        sym_check = guards.validate_symbol(symbol)
        if not sym_check.passed:
            return {"error": sym_check.message}

        try:
            quote = client.get_quote(symbol.upper())
            current_price = quote["mid"]
        except Exception:
            current_price = limit_price or stop_price or 0.0

        param_check = guards.validate_order_params(
            symbol=symbol, qty=qty, side=side, order_type=order_type,
            limit_price=limit_price, stop_price=stop_price, current_price=current_price,
        )
        if not param_check.passed:
            return {"error": param_check.message}

        price_for_calc = limit_price or stop_price or current_price
        estimated_value = round(qty * price_for_calc, 2)

        preview = {
            "preview": True,
            "symbol": symbol.upper(),
            "qty": qty,
            "side": side,
            "order_type": order_type,
            "limit_price": limit_price,
            "stop_price": stop_price,
            "time_in_force": time_in_force,
            "current_price": current_price,
            "estimated_value": estimated_value,
            "watermark": "[PAPER TRADING — NO REAL MONEY]",
        }
        if param_check.action == "warn":
            preview["warning"] = param_check.message

        if not confirm:
            state.set_pending({"symbol": symbol.upper(), "qty": qty, "side": side,
                               "order_type": order_type, "limit_price": limit_price,
                               "stop_price": stop_price, "time_in_force": time_in_force})
            return {**preview, "action_required": "Reply 'yes' to confirm this order."}

        # confirm=True — enforce that preview was shown first
        if not state.has_pending():
            return {"error": "No pending order. Call place_order with confirm=False first."}

        # Layer 4 — execution guards
        try:
            acct = client.get_account()
            portfolio_value = acct["portfolio_value"]
        except Exception:
            portfolio_value = 100_000.0

        exec_check = guards.check_execution(
            symbol=symbol.upper(), qty=qty, side=side,
            estimated_value=estimated_value, portfolio_value=portfolio_value,
        )
        if not exec_check.passed:
            state.clear_pending()
            return {"error": exec_check.message}

        if exec_check.action == "warn":
            # Re-set pending with warning acknowledged flag; surface to user
            state.set_pending({**state.get_pending(), "warned": True})
            return {**preview, "warning": exec_check.message,
                    "action_required": "Warning noted above. Reply 'yes' to confirm anyway."}

        # Execute
        state.clear_pending()
        order = client.place_order(
            symbol=symbol.upper(), qty=qty, side=side, order_type=order_type,
            limit_price=limit_price, stop_price=stop_price, time_in_force=time_in_force,
        )

        # Layer 5 — output guard
        confirm_check = guards.validate_confirmation(order)
        if not confirm_check.passed:
            return {"error": confirm_check.message, "raw": order}

        trade_id = state.record_trade(
            {"symbol": symbol.upper(), "qty": qty, "side": side, "order_type": order_type,
             "limit_price": limit_price, "stop_price": stop_price},
            alpaca_order=order,
        )

        # Layer 5 — post-trade exposure check
        exposure_check = guards.check_post_trade_exposure(
            new_position_value=estimated_value,
            portfolio_value=portfolio_value,
            symbol=symbol.upper(),
        )

        result = {**order, "trade_id": trade_id, "watermark": "[PAPER TRADING — NO REAL MONEY]"}
        if exposure_check.action == "warn":
            result["post_trade_warning"] = exposure_check.message
        return result

    @mcp.tool()
    def cancel_order(order_id: str) -> dict:
        """Cancel a specific order by ID."""
        return {"success": client.cancel_order(order_id), "order_id": order_id}

    @mcp.tool()
    def cancel_all_orders() -> dict:
        """Cancel all open pending orders."""
        return {"cancelled": client.cancel_all_orders()}

    @mcp.tool()
    def get_portfolio_history(period: str = "1W") -> dict:
        """
        Get equity curve for charting.
        period: '1D' | '1W' | '1M' | '3M' | '1A'
        """
        return client.get_portfolio_history(period)

    @mcp.tool()
    def get_asset_info(symbol: str) -> dict:
        """Check whether a symbol is tradeable, shortable, and fractionable."""
        return client.get_asset(symbol.upper())
