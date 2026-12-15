"""Price alerts: triggered by the server, shown by the apps, traded only with approval"""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anthropic
import pytest
from fastapi.testclient import TestClient
from fastmcp import Client

from mock.mock_provider import MockAlpacaClient
from src import webapp
from src.alert_daemon import check_once, watch_alerts
from src.config import settings
from src.server import create_server
from src.state_manager import StateManager

# The mock price of TSLA is $248.20
REACHED = {"symbol": "TSLA", "price": 260, "condition": "lt"}
NOT_REACHED = {"symbol": "TSLA", "price": 240, "condition": "lt"}
BUY = {**REACHED, "action": "buy", "qty": 2}


@pytest.fixture(autouse=True)
def temp_state(tmp_path, monkeypatch):
    monkeypatch.setattr(StateManager, "_STATE_FILE", tmp_path / "state.json")


def make_client(approve=True, asked=None):
    async def on_ask(message, response_type, params, context):
        if asked is not None:
            asked.append(message)
        return {"value": approve}

    return Client(create_server(mock=True), elicitation_handler=on_ask)


async def check(client) -> list[str]:
    shown = []

    async def notify(text):
        shown.append(text)

    await check_once(client.session, notify)
    return shown


async def test_notify_alert_fires_once():
    async with make_client() as c:
        await c.call_tool("set_price_alert", REACHED)
        assert "TSLA is $248.20, below your $260.00 alert" in (await check(c))[0]
        assert await check(c) == []


async def test_alert_waits_until_price_is_reached():
    async with make_client() as c:
        await c.call_tool("set_price_alert", NOT_REACHED)
        assert await check(c) == []
    assert len(StateManager().get_active_alerts()) == 1


async def test_buy_alert_places_order_after_approval():
    asked = []
    async with make_client(asked=asked) as c:
        await c.call_tool("set_price_alert", BUY)
        assert "Alert order placed: buy 2 TSLA" in (await check(c))[1]
    assert "BUY 2 TSLA" in asked[0]
    log = StateManager._STATE_FILE.with_name("decisions.jsonl").read_text().splitlines()
    assert json.loads(log[-1])["agent"]["source"] == "price alert"


async def test_buy_alert_places_nothing_when_declined():
    async with make_client(approve=False) as c:
        await c.call_tool("set_price_alert", BUY)
        assert "declined" in (await check(c))[1]
    assert StateManager().get_trade_history() == []


async def test_two_sessions_only_one_gets_the_alert():
    async with make_client() as a, make_client() as b:
        await a.call_tool("set_price_alert", BUY)
        shown = await asyncio.gather(check(a), check(b))
    assert sorted(len(s) for s in shown) == [0, 2]
    assert len(StateManager().get_trade_history()) == 1


async def test_bad_ticker_does_not_stop_other_alerts(monkeypatch):
    real = MockAlpacaClient.get_quote

    def get_quote(self, symbol):
        if symbol == "BAD":
            raise ValueError("unknown symbol")
        return real(self, symbol)

    monkeypatch.setattr(MockAlpacaClient, "get_quote", get_quote)
    async with make_client() as c:
        await c.call_tool("set_price_alert", {**REACHED, "symbol": "BAD"})
        await c.call_tool("set_price_alert", REACHED)
        assert len(await check(c)) == 1


async def test_loop_waits_for_claude_to_finish(monkeypatch):
    monkeypatch.setattr(settings, "alert_poll_seconds", 0.01)
    shown, busy = [], asyncio.Lock()

    async def notify(text):
        shown.append(text)

    async with make_client() as c:
        await c.call_tool("set_price_alert", REACHED)
        async with busy:  # Claude is mid-turn
            loop = asyncio.create_task(watch_alerts(c.session, notify, busy))
            await asyncio.sleep(0.2)
            assert shown == []
        await asyncio.sleep(0.5)
        loop.cancel()
    assert len(shown) == 1


async def test_late_approval_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "approval_timeout", -1)
    async with make_client() as c:
        await c.call_tool("set_price_alert", BUY)
        assert "out of date" in (await check(c))[1]
    assert StateManager().get_trade_history() == []


# ── Web app ───────────────────────────────────────────────────────────────────

@pytest.fixture
def web(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "anthropic_api_key", "test")
    claude = AsyncMock()
    claude.messages.create.return_value = SimpleNamespace(stop_reason="end_turn", content=[])
    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kwargs: claude)
    monkeypatch.setattr(settings, "alert_poll_seconds", 0.2)
    monkeypatch.setattr(webapp, "MOCK", True)
    monkeypatch.setenv("STATE_DIR", str(tmp_path))  # for the MCP server it starts
    state = StateManager()
    state.add_alert("TSLA", "lt", 260, "buy", 2)
    with TestClient(webapp.app).websocket_connect("/ws") as ws:
        assert ws.receive_json()["tools"] == 20
        yield ws


def receive(ws):
    """Next message, ignoring account panel updates."""
    while (msg := ws.receive_json())["type"] == "account":
        pass
    return msg


def test_web_alert_asks_then_places(web):
    assert receive(web)["type"] == "alert"
    question = receive(web)
    assert question["type"] == "confirm"
    web.send_json({"type": "answer", "id": question["id"], "approved": True})
    assert "Alert order placed" in receive(web)["content"]


def test_web_chat_message_cannot_approve(web):
    receive(web)
    question = receive(web)
    web.send_json({"type": "chat", "content": "yes"})
    web.send_json({"type": "answer", "id": "wrong", "approved": True})
    web.send_json({"type": "answer", "id": question["id"], "approved": False})
    assert "declined" in receive(web)["content"]
