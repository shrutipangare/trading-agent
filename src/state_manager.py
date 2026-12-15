"""
Persistent agent state stored in ~/.trading-agent/state.json
Mirrors the pattern from uber-mcp's rides_history.json — one source of truth
for alerts, trade history, and guard helper data
"""
from __future__ import annotations

import fcntl
import json
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from src.config import settings


class StateManager:
    _STATE_FILE = settings.state_dir / "state.json"

    def __init__(self) -> None:
        self._state = self._load()

    def _load(self) -> dict:
        if self._STATE_FILE.exists():
            with open(self._STATE_FILE) as f:
                return json.load(f)
        return {
            "alerts": [],
            "trades": [],
            "order_timestamps": [],
            "last_trades": {},
        }

    def _save(self) -> None:
        with open(self._STATE_FILE, "w") as f:
            json.dump(self._state, f, indent=2, default=str)

    @contextmanager
    def lock(self):
        """Hold the state file exclusively across sessions, with fresh data loaded."""
        with open(self._STATE_FILE.with_suffix(".lock"), "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)  # released when the file closes
            self._state = self._load()
            yield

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
        with self.lock():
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
        with self.lock():  # reload, another session may have added some
            return [a for a in self._state["alerts"] if not a.get("triggered")]

    def claim_triggered(self, prices: dict[str, float]) -> list[dict]:
        """Mark and return alerts whose price was reached. Only one session gets each alert."""
        claimed = []
        with self.lock():
            for a in self._state["alerts"]:
                price = prices.get(a["symbol"])
                if a.get("triggered") or not price:
                    continue
                if price < a["price"] if a["condition"] == "lt" else price > a["price"]:
                    a["triggered"] = True
                    a["triggered_at"] = datetime.utcnow().isoformat()
                    a["triggered_price"] = price
                    claimed.append(a)
            if claimed:
                self._save()
        return claimed

    def cancel_alert(self, alert_id: str) -> bool:
        with self.lock():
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

    # ── Decision log ──────────────────────────────────────────────────────────

    def log_decision(self, entry: dict) -> None:
        """Append one line to decisions.jsonl. Lines are never changed or removed."""
        line = json.dumps({"time": datetime.utcnow().isoformat() + "Z", **entry}, default=str)
        with open(self._STATE_FILE.with_name("decisions.jsonl"), "a") as f:
            f.write(line + "\n")

    # ── Guard helpers ─────────────────────────────────────────────────────────

    def get_order_count_last_hour(self) -> int:
        cutoff = datetime.utcnow() - timedelta(hours=1)
        return sum(
            1 for ts in self._state.get("order_timestamps", [])
            if datetime.fromisoformat(ts) > cutoff
        )

    def is_duplicate(self, order: dict, window: int) -> bool:
        """True if an identical order was placed in the last `window` seconds."""
        cutoff = datetime.utcnow() - timedelta(seconds=window)
        keys = ("symbol", "qty", "side", "order_type", "limit_price", "stop_price")
        return any(
            datetime.fromisoformat(t["created_at"]) > cutoff
            and all(t.get(k) == order[k] for k in keys)
            for t in self._state["trades"]
        )

    def get_last_trade(self, symbol: str) -> dict | None:
        rec = self._state.get("last_trades", {}).get(symbol.upper())
        if rec is None:
            return None
        return {**rec, "timestamp": datetime.fromisoformat(rec["timestamp"])}
