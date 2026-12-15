"""
alpaca-trading-mcp tools — account, positions, orders
place_order asks the user for approval through MCP elicitation, so the model
can propose an order but never approve one
"""
from __future__ import annotations

import time
import uuid

from fastmcp import Context, FastMCP

from src.clients.alpaca_client import AlpacaClient
from src.config import settings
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

    def check_order(order: dict) -> dict:
        """
        Run every guard on live data.
        Returns "checks" (each result, for the decision log) plus either "error"
        or the price, value and warnings to show the user.
        """
        checks: list[dict] = []

        def record(name: str, result) -> bool:
            checks.append({"check": name, "result": result.action, "message": result.message})
            return result.passed

        def blocked(message: str) -> dict:
            return {"error": message, "checks": checks}

        if not record("symbol", guards.validate_symbol(order["symbol"])):
            return blocked(checks[-1]["message"])

        # No live data means no trade: never check against guessed numbers
        try:
            price = client.get_quote(order["symbol"])["mid"]
            account = client.get_account()
            portfolio_value = account["portfolio_value"]
            positions = client.get_positions()
            open_orders = client.get_orders("open")
            spy_change = client.get_daily_change("SPY")
        except Exception as e:
            return blocked(f"Live account data unavailable, order refused: {e}")
        if price <= 0 or portfolio_value <= 0:
            return blocked("Live account data invalid, order refused.")

        params = {k: v for k, v in order.items() if k != "time_in_force"}
        if not record("parameters", guards.validate_order_params(**params, current_price=price)):
            return blocked(checks[-1]["message"])

        value = round(order["qty"] * (order["limit_price"] or order["stop_price"] or price), 2)
        record("duplicate", guards.check_duplicate(order))
        record("exposure", guards.check_exposure(
            order=order, order_value=value, price=price, positions=positions,
            open_orders=open_orders, portfolio_value=portfolio_value,
        ))
        record("daily_loss", guards.check_daily_loss(
            order["side"], account["equity"], account["last_equity"],
        ))
        record("circuit_breaker", guards.check_circuit_breaker(order["side"], spy_change))
        record("execution", guards.check_execution(
            symbol=order["symbol"], qty=order["qty"], side=order["side"],
            estimated_value=value, portfolio_value=portfolio_value,
        ))
        for check in checks:
            if check["result"] == "block":
                return blocked(check["message"])

        warnings = [c["message"] for c in checks if c["result"] == "warn"]
        return {"price": price, "value": value, "warnings": warnings, "checks": checks}

    @mcp.tool()
    async def place_order(
        ctx: Context,
        symbol: str,
        qty: float,
        side: str,
        reason: str,
        order_type: str = "market",
        limit_price: float | None = None,
        stop_price: float | None = None,
        time_in_force: str = "day",
    ) -> dict:
        """
        Place a paper trading order. Call once: the server shows the user the
        exact order and waits for their approval before anything is submitted.

        Args:
            symbol: Ticker (e.g. 'AAPL')
            qty: Number of shares
            side: 'buy' or 'sell'
            reason: Why this order, in 1-2 sentences: what the user asked for and
                what data you relied on. Saved in the decision log
            order_type: 'market' | 'limit' | 'stop' | 'stop_limit'
            limit_price: Required for limit / stop_limit
            stop_price: Required for stop / stop_limit
            time_in_force: 'day' (cancels at close) | 'gtc' (good till cancelled)
        """
        order = {
            "symbol": symbol.upper(), "qty": qty, "side": side.lower(),
            "order_type": order_type, "limit_price": limit_price, "stop_price": stop_price,
            "time_in_force": time_in_force,
        }
        decision_id = f"decision-{uuid.uuid4().hex[:8]}"

        # Sent by our CLI and web app, not by the model. None for other MCP clients
        meta = ctx.request_context.meta
        agent = (meta.model_dump() if meta else {}).get("agent")

        def log(outcome: str, checked: dict, **details) -> None:
            state.log_decision({
                "decision_id": decision_id, "outcome": outcome, "order": order,
                "reason_given": reason, "agent": agent,
                "price": checked.get("price"), "value": checked.get("value"),
                "checks": checked["checks"], **details,
            })

        def refuse(outcome: str, checked: dict, message: str) -> dict:
            log(outcome, checked, reason=message)
            return {"error": message, "decision_id": decision_id}

        checked = check_order(order)
        if "error" in checked:
            return refuse("blocked", checked, checked["error"])

        prices = "".join(
            f", {name} ${p:,.2f}" for name, p in (("limit", limit_price), ("stop", stop_price)) if p
        )
        question = "\n".join([
            "[PAPER TRADING — NO REAL MONEY]",
            f"{order['side'].upper()} {qty:g} {order['symbol']} ({order_type}{prices}, {time_in_force})",
            f"Current price ${checked['price']:,.2f}, estimated value ${checked['value']:,.2f}",
            *(f"WARNING: {w}" for w in checked["warnings"]),
            "Place this order?",
        ])
        log("asked", checked)  # logged first, so an unanswered question still leaves a record
        asked_at = time.monotonic()
        try:
            answer = await ctx.elicit(question, response_type=bool)
        except Exception as e:
            return refuse("no_answer", checked, f"Could not get user approval, order not placed: {e}")
        if answer.action != "accept" or answer.data is not True:
            return refuse("declined", checked, "User declined the order. Do not retry unless they ask.")
        if time.monotonic() - asked_at > settings.approval_timeout:
            return refuse("expired", checked,
                          f"Approved after more than {settings.approval_timeout}s, so the price may be "
                          f"out of date. Order not placed.")

        # Re-check under the lock: things may have changed while the user was deciding
        with state.lock():
            rechecked = check_order(order)
            if "error" in rechecked:
                return refuse("blocked", rechecked, rechecked["error"])
            if len(rechecked["warnings"]) > len(checked["warnings"]):
                return refuse("blocked", rechecked,
                              f"New warning since approval, order not placed: {rechecked['warnings']}")

            try:
                result = client.place_order(**order)
            except Exception as e:
                return refuse("failed", rechecked,
                              f"Broker error, check open orders before trying again: {e}")

            # Layer 5 — output guard
            confirm_check = guards.validate_confirmation(result)
            if not confirm_check.passed:
                return {**refuse("rejected", rechecked, confirm_check.message), "raw": result}

            trade_id = state.record_trade(order, alpaca_order=result)
            log("placed", rechecked, trade_id=trade_id, broker_order_id=result["id"])

        return {"message": "The user approved this order and it was placed.", **result,
                "trade_id": trade_id, "decision_id": decision_id, "watermark": "[PAPER TRADING — NO REAL MONEY]"}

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
