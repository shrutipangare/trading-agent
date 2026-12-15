"""
Price alert loop, run by the CLI and web app while they are open

The server finds alerts whose price was reached. 'notify' alerts are shown to
the user. 'buy' and 'sell' alerts go through place_order like any other order,
so every check runs and the user is asked before anything is placed.
"""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from mcp import ClientSession

from src.config import settings

# Called by the apps, not shown to Claude
APP_ONLY_TOOLS = {"check_alerts"}

Notify = Callable[[str], Awaitable[None]]


async def check_once(session: ClientSession, notify: Notify) -> None:
    result = await session.call_tool("check_alerts", {})
    if result.isError:
        raise RuntimeError(result.content[0].text)

    for alert in result.structuredContent["result"]:
        symbol, action, qty = alert["symbol"], alert["action"], alert["qty"]
        moved = "below" if alert["condition"] == "lt" else "above"
        event = f"{symbol} is ${alert['triggered_price']:,.2f}, {moved} your ${alert['price']:,.2f} alert"
        await notify(event)
        if action == "notify":
            continue

        order_type = alert["order_type"] or "market"
        placed = await session.call_tool(
            "place_order",
            {
                "symbol": symbol, "qty": qty, "side": action, "order_type": order_type,
                "limit_price": alert["price"] if order_type == "limit" else None,
                "reason": f"Price alert: {event}",
            },
            meta={"agent": {"source": "price alert", "alert_id": alert["id"]}},
        )
        order = placed.structuredContent or {}
        if placed.isError or "error" in order:
            await notify(f"Alert order not placed: {order.get('error') or placed.content[0].text}")
        else:
            await notify(f"Alert order placed: {action} {qty:g} {symbol} (ID: {order['id']})")


async def watch_alerts(session: ClientSession, notify: Notify, busy: asyncio.Lock) -> None:
    """Check every few seconds. `busy` keeps alerts from interrupting Claude mid-turn."""
    failing = False
    while True:
        await asyncio.sleep(settings.alert_poll_seconds)
        try:
            async with busy:
                await check_once(session, notify)
            failing = False
        except Exception as e:
            if not failing:  # say it once, not on every retry
                await notify(f"Price alerts are not working right now, still retrying: {e}")
            failing = True
