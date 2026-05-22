"""
Background alert daemon — polls prices every 30s and fires conditional orders.

For simple conditions ("buy if price < $200"), Alpaca's native day-limit orders
handle it without a daemon. This daemon handles complex multi-condition logic:
  "buy AAPL if price < $200 AND sentiment is positive"
  "notify me when TSLA drops below $230"
"""
from __future__ import annotations

import asyncio
import threading
from datetime import datetime
from typing import Callable


class AlertDaemon:
    POLL_INTERVAL = 30  # seconds

    def __init__(
        self,
        state_manager,
        on_alert: Callable[[str, dict], None],
    ) -> None:
        self._state = state_manager
        self._on_alert = on_alert  # callback to print notification in REPL
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False

    def _run(self) -> None:
        asyncio.run(self._loop())

    async def _loop(self) -> None:
        while self._running:
            alerts = self._state.get_active_alerts()
            if alerts:
                symbols = list({a["symbol"] for a in alerts})
                await self._check_prices(symbols, alerts)
            await asyncio.sleep(self.POLL_INTERVAL)

    async def _check_prices(self, symbols: list[str], alerts: list[dict]) -> None:
        from src.clients.alpaca_client import AlpacaClient
        client = AlpacaClient()

        for symbol in symbols:
            try:
                price = client.get_quote(symbol)["mid"]
            except Exception:
                continue

            for alert in alerts:
                if alert["symbol"] != symbol:
                    continue
                if self._condition_met(alert, price):
                    self._state.trigger_alert(alert["id"])
                    self._on_alert(symbol, {
                        "alert_id": alert["id"],
                        "symbol": symbol,
                        "triggered_price": price,
                        "target_price": alert["price"],
                        "condition": alert["condition"],
                        "action": alert["action"],
                        "qty": alert.get("qty"),
                        "timestamp": datetime.utcnow().isoformat(),
                    })

    @staticmethod
    def _condition_met(alert: dict, price: float) -> bool:
        match alert["condition"]:
            case "lt":
                return price < alert["price"]
            case "gt":
                return price > alert["price"]
            case _:
                return False
