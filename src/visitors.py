"""
Shared demo: who is visiting, what they did, and how much they may use

Used only when DEMO_CODE is set. Each person has their own code and folder:
  <data_dir>/visitors/<name>/
    activity.jsonl    every message, reply, tool call and tool result
    decisions.jsonl   every order request and its checks (written by the MCP server)
    state.json        their alerts and trades (written by the MCP server)
"""
from __future__ import annotations

import asyncio
import hmac
import json
import re
from datetime import datetime

from fastapi import WebSocket

from src.config import settings


def people() -> dict[str, str]:
    """DEMO_CODE as {code: name}. Written as Name:code pairs, separated by commas."""
    result = {}
    for pair in settings.demo_code.split(","):
        name, _, code = (part.strip() for part in pair.partition(":"))
        if not name or len(code) < 8:
            raise ValueError("DEMO_CODE must look like Asha:some-long-code,Ben:another-long-code")
        result[code] = name
    return result


class Visitor:
    def __init__(self, name: str) -> None:
        self.name = name
        self.id = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "visitor"
        self.folder = settings.data_dir / "visitors" / self.id
        self.folder.mkdir(parents=True, exist_ok=True)

    def save(self, event: str, **data) -> None:
        line = json.dumps({"time": datetime.utcnow().isoformat() + "Z", "name": self.name,
                           "event": event, **data}, default=str)
        with open(self.folder / "activity.jsonl", "a") as f:
            f.write(line + "\n")

    def use_message(self) -> str | None:
        """Count one message against today's limits. Returns why it is refused, or None."""
        path = settings.data_dir / "usage.json"
        today = datetime.utcnow().date().isoformat()
        usage = json.loads(path.read_text()) if path.exists() else {}
        if usage.get("date") != today:
            usage = {"date": today, "total": 0, "visitors": {}}

        mine = usage["visitors"].get(self.id, 0)
        if mine >= settings.messages_per_visitor:
            return f"You have used all {settings.messages_per_visitor} messages for today."
        if usage["total"] >= settings.messages_per_day:
            return "The demo has reached its message limit for today. Please try again tomorrow."

        usage["visitors"][self.id] = mine + 1
        usage["total"] += 1
        path.write_text(json.dumps(usage))
        return None


async def log_in(websocket: WebSocket) -> Visitor | None:
    """Ask the page for a code and find out who it belongs to."""
    await websocket.send_json({"type": "login"})
    try:
        msg = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        typed = str(msg["code"]).strip().lower().encode()
        name = next((n for c, n in people().items() if hmac.compare_digest(typed, c.lower().encode())), None)
        if name is None:
            await asyncio.sleep(1)  # slow down guessing
            await websocket.send_json({"type": "login_failed", "content": "That code didn’t work. Check it and try again."})
            return None
        visitor = Visitor(name)
    except Exception:
        return None  # page closed, or not our page
    visitor.save("connected")
    return visitor
