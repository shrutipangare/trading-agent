"""Shared demo: access code, separate visitors, saved activity and limits"""
import json
from types import SimpleNamespace

import anthropic
import pytest
from fastapi.testclient import TestClient

from src import webapp
from src.config import settings
from src.visitors import Visitor, people

CODES = "Asha:test-code-1,Ben:test-code-2"


class FakeClaude:
    """Buys 10 AAPL for 'buy', loops forever for 'loop', answers anything else."""

    def __init__(self, **kwargs):
        self.messages = self

    async def create(self, messages, **kwargs):
        last = messages[-1]["content"]
        looping = messages[0]["content"] == "loop"
        if last == "buy" or looping:
            tool, args = ("get_account", {}) if looping else (
                "place_order", {"symbol": "AAPL", "qty": 10, "side": "buy", "reason": "asked"})
            block = SimpleNamespace(type="tool_use", id="t1", name=tool, input=args)
            return SimpleNamespace(model="fake", id="m1", stop_reason="tool_use", content=[block])
        block = SimpleNamespace(type="text", text="done")
        return SimpleNamespace(model="fake", id="m1", stop_reason="end_turn", content=[block])


@pytest.fixture(autouse=True)
def demo(monkeypatch, tmp_path):
    monkeypatch.setattr(anthropic, "AsyncAnthropic", FakeClaude)
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    monkeypatch.setattr(settings, "demo_code", CODES)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(webapp, "MOCK", True)


def connect():
    return TestClient(webapp.app).websocket_connect("/ws")


def log_in(ws, code="test-code-1"):
    """Enter a code and return the answer, after the account panel if it was let in."""
    assert ws.receive_json()["type"] == "login"
    ws.send_json({"type": "login", "code": code})
    answer = ws.receive_json()
    if answer["type"] == "ready":
        assert ws.receive_json()["type"] == "account"
    return answer


def send(ws, text):
    """Send a message, approve any order, and return the final answer."""
    ws.send_json({"type": "chat", "content": text})
    while True:
        msg = ws.receive_json()
        if msg["type"] == "confirm":
            ws.send_json({"type": "answer", "id": msg["id"], "approved": True})
        if msg["type"] in ("reply", "error"):
            return msg


def saved(visitor_id, file):
    path = settings.data_dir / "visitors" / visitor_id / file
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_wrong_code_is_refused():
    with connect() as ws:
        assert log_in(ws, code="wrong")["type"] == "login_failed"
    assert not (settings.data_dir / "visitors").exists()


def test_everything_is_saved_per_visitor():
    with connect() as a:
        assert log_in(a)["name"] == "Asha"
        assert send(a, "buy")["type"] == "reply"
        assert a.receive_json()["trades"][0]["symbol"] == "AAPL"  # shown in the account panel
    with connect() as b:
        assert log_in(b, code=" Test-Code-2 ")["name"] == "Ben"
        send(b, "hello")

    assert [e["event"] for e in saved("asha", "activity.jsonl")] == ["connected", "message", "tool", "reply"]
    assert saved("asha", "decisions.jsonl")[-1]["outcome"] == "placed"
    assert [e.get("content") for e in saved("ben", "activity.jsonl")] == [None, "hello", "done"]
    assert not (settings.data_dir / "visitors" / "ben" / "decisions.jsonl").exists()


def test_daily_limits(monkeypatch):
    monkeypatch.setattr(settings, "messages_per_visitor", 1)
    monkeypatch.setattr(settings, "messages_per_day", 2)
    a, b, c = (Visitor(name) for name in ("a", "b", "c"))
    assert a.use_message() is None
    assert "used all 1" in a.use_message()
    assert b.use_message() is None
    assert "limit for today" in c.use_message()


def test_limit_is_enforced_in_chat(monkeypatch):
    monkeypatch.setattr(settings, "messages_per_visitor", 0)
    with connect() as ws:
        log_in(ws)
        assert "used all" in send(ws, "hello")["content"]


def test_one_message_cannot_loop_forever():
    with connect() as ws:
        log_in(ws)
        assert send(ws, "loop")["type"] == "error"


def test_full_demo_turns_visitors_away(monkeypatch):
    monkeypatch.setattr(settings, "max_visitors", 1)
    with connect() as first:
        log_in(first)
        with connect() as second:
            assert "Too many" in log_in(second)["content"]


def test_idle_visitor_is_disconnected(monkeypatch):
    monkeypatch.setattr(settings, "idle_timeout", 0.1)
    with connect() as ws:
        log_in(ws)
        assert "disconnected" in ws.receive_json()["content"]


@pytest.mark.parametrize("value", ["just-one-long-code", "Asha:short", "Asha:test-code-1,"])
def test_badly_written_codes_stop_the_app(monkeypatch, value):
    monkeypatch.setattr(settings, "demo_code", value)
    with pytest.raises(ValueError):
        people()
    with pytest.raises(SystemExit):
        webapp.main()


def test_live_trading_cannot_be_shared(monkeypatch):
    monkeypatch.setattr(webapp, "MOCK", False)
    with pytest.raises(SystemExit):
        webapp.main()


def test_only_this_computer_without_a_code(monkeypatch):
    started = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kwargs: started.update(kwargs))
    monkeypatch.setattr(settings, "demo_code", "")
    webapp.main()
    assert started["host"] == "127.0.0.1"
