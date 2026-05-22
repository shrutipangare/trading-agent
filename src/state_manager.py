"""
Persistent agent state stored in ~/.trading-agent/state.json.
Mirrors the pattern from uber-mcp's rides_history.json — one source of truth
for alerts, trade history, and guard helper data.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from src.config import settings


class StateManager:
    _STATE_FILE = settings.state_dir / "state.json"

    def __init__(self) -> None:
        self._state = self._load()
        self._pending_order: dict | None = None  # awaiting confirm=True
        self._spy_change: float | None = None    # cached for circuit breaker

    def _load(self) -> dict:
        if self._STATE_FILE.exists():
            with open(self._STATE_FILE) as f:
                return json.load(f)
        return {
            "alerts": [],
            "trades": [],
            "order_timestamps": [],
            "last_trades": {},
            "daily_pnl_pct": 0.0,
        }

    def _save(self) -> None:
        with open(self._STATE_FILE, "w") as f:
            json.dump(self._state, f, indent=2, default=str)

    # ── Pending order (confirm flow) ──────────────────────────────────────────

    def set_pending(self, params: dict) -> None:
        self._pending_order = params

    def get_pending(self) -> dict | None:
        return self._pending_order

    def clear_pending(self) -> None:
        self._pending_order = None

    def has_pending(self) -> bool:
        return self._pending_order is not None

    # ── Price alerts ──────────────────────────────────────────────────────────

    def add_alert(
        self,
        symbol: str,
        condition: str,
        price: float,
        action: str = "notify",
        qty: float | None = None,
        order_type: str | None = None,
    ) -> str:
        alert_id = f"alert-{uuid.uuid4().hex[:8]}"
        self._state["alerts"].append({
            "id": alert_id,
            "symbol": symbol.upper(),
            "condition": condition,   # "lt" | "gt"
            "price": price,
            "action": action,         # "notify" | "buy" | "sell"
            "qty": qty,
            "order_type": order_type,
            "created_at": datetime.utcnow().isoformat(),
            "triggered": False,
        })
        self._save()
        return alert_id

    def get_active_alerts(self) -> list[dict]:
        return [a for a in self._state["alerts"] if not a.get("triggered")]

    def trigger_alert(self, alert_id: str) -> None:
        for a in self._state["alerts"]:
            if a["id"] == alert_id:
                a["triggered"] = True
                a["triggered_at"] = datetime.utcnow().isoformat()
        self._save()

    def cancel_alert(self, alert_id: str) -> bool:
        before = len(self._state["alerts"])
        self._state["alerts"] = [a for a in self._state["alerts"] if a["id"] != alert_id]
        self._save()
        return len(self._state["alerts"]) < before

    # ── Trade history ─────────────────────────────────────────────────────────

    def record_trade(self, params: dict, alpaca_order: dict | None = None) -> str:
        trade_id = f"trade-{uuid.uuid4().hex[:8]}"
        symbol = params.get("symbol", "").upper()

        self._state["trades"].append({
            "id": trade_id,
            "alpaca_order_id": alpaca_order.get("id") if alpaca_order else None,
            **params,
            "created_at": datetime.utcnow().isoformat(),
        })

        # update last-trade index for wash-trade detection
        self._state["last_trades"][symbol] = {
            "side": params.get("side"),
            "timestamp": datetime.utcnow().isoformat(),
        }

        # update velocity index (keep last 100)
        self._state["order_timestamps"].append(datetime.utcnow().isoformat())
        self._state["order_timestamps"] = self._state["order_timestamps"][-100:]

        self._save()
        return trade_id

    def get_trade_history(self, limit: int = 50) -> list[dict]:
        return self._state["trades"][-limit:]

    # ── Guard helpers ─────────────────────────────────────────────────────────

    def get_order_count_last_hour(self) -> int:
        from datetime import timezone
        cutoff = datetime.now(timezone.utc).timestamp() - 3600
        return sum(
            1 for ts in self._state.get("order_timestamps", [])
            if datetime.fromisoformat(ts).timestamp() > cutoff
        )

    def get_last_trade(self, symbol: str) -> dict | None:
        rec = self._state.get("last_trades", {}).get(symbol.upper())
        if rec is None:
            return None
        return {**rec, "timestamp": datetime.fromisoformat(rec["timestamp"])}

    def get_daily_pnl_pct(self) -> float:
        return self._state.get("daily_pnl_pct", 0.0)

    def update_daily_pnl_pct(self, pct: float) -> None:
        self._state["daily_pnl_pct"] = pct
        self._save()

    def get_spy_daily_change(self) -> float | None:
        return self._spy_change

    def update_spy_change(self, change: float) -> None:
        self._spy_change = change
