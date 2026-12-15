"""Order flow tests: real MCP client and server in memory, mock broker."""
import asyncio
import json

import pytest
from fastmcp import Client

from agent import cli_agent
from mock import mock_provider
from src import webapp
from src.server import create_server
from src.state_manager import StateManager

AAPL = {"symbol": "AAPL", "qty": 10, "side": "buy", "reason": "user asked"}


@pytest.fixture(autouse=True)
def temp_state(tmp_path, monkeypatch):
    monkeypatch.setattr(StateManager, "_STATE_FILE", tmp_path / "state.json")


def make_client(approve=True, asked=None):
    async def on_ask(message, response_type, params, context):
        if asked is not None:
            asked.append(message)
        return {"value": approve}

    return Client(create_server(mock=True), elicitation_handler=on_ask)


async def call(client, tool, **args):
    return json.loads((await client.call_tool(tool, args)).content[0].text)


async def test_approved_order_is_placed():
    asked = []
    async with make_client(asked=asked) as c:
        result = await call(c, "place_order", **AAPL)
    assert result["status"] == "accepted"
    assert "user approved" in result["message"]
    assert "BUY 10 AAPL" in asked[0]


async def test_declined_order_is_not_placed():
    async with make_client(approve=False) as c:
        assert "declined" in (await call(c, "place_order", **AAPL))["error"]
    assert StateManager().get_trade_history() == []


async def test_client_that_cannot_ask_is_refused():
    async with Client(create_server(mock=True)) as c:
        assert "approval" in (await call(c, "place_order", **AAPL))["error"]


async def test_model_has_no_confirm_argument():
    async with make_client() as c:
        tool = next(t for t in await c.list_tools() if t.name == "place_order")
    assert "confirm" not in tool.inputSchema["properties"]
    assert "ctx" not in tool.inputSchema["properties"]


async def test_two_agents_same_order_only_one_placed():
    both_asked = asyncio.Barrier(2)

    async def on_ask(message, response_type, params, context):
        await both_asked.wait()  # both pass the first check before either is approved
        return {"value": True}

    async with (
        Client(create_server(mock=True), elicitation_handler=on_ask) as a,
        Client(create_server(mock=True), elicitation_handler=on_ask) as b,
    ):
        results = await asyncio.gather(
            call(a, "place_order", **AAPL), call(b, "place_order", **AAPL)
        )
    assert sum("error" in r for r in results) == 1
    assert "Duplicate" in next(r["error"] for r in results if "error" in r)


async def test_total_exposure_is_capped():
    async with make_client() as c:
        for qty in (80, 81):  # each ~17% of the portfolio
            assert "error" not in await call(c, "place_order", **{**AAPL, "qty": qty})
        blocked = await call(c, "place_order", **{**AAPL, "qty": 82})
    assert "per-symbol limit" in blocked["error"]


async def test_quick_sell_warns_then_goes_through():
    asked = []
    async with make_client(asked=asked) as c:
        await call(c, "place_order", **AAPL)
        assert (await call(c, "place_order", **{**AAPL, "side": "sell"}))["status"] == "accepted"
    assert "wash trade" in asked[1]


async def test_velocity_limit():
    async with make_client() as c:
        for qty in range(1, 11):
            assert "error" not in await call(c, "place_order", **{**AAPL, "qty": qty})
        assert "Velocity" in (await call(c, "place_order", **{**AAPL, "qty": 11}))["error"]


# ── Decision log ──────────────────────────────────────────────────────────────

def decisions():
    path = StateManager._STATE_FILE.with_name("decisions.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines()]


async def test_log_placed_order():
    async with make_client() as c:
        result = await call(c, "place_order", **AAPL)
    asked, placed = decisions()
    assert (asked["outcome"], placed["outcome"]) == ("asked", "placed")
    assert asked["decision_id"] == placed["decision_id"] == result["decision_id"]
    assert placed["broker_order_id"] == result["id"]
    assert [c["check"] for c in placed["checks"]] == [
        "symbol", "parameters", "duplicate", "exposure",
        "daily_loss", "circuit_breaker", "execution"]


async def test_log_declined_order():
    async with make_client(approve=False) as c:
        await call(c, "place_order", **AAPL)
    assert [d["outcome"] for d in decisions()] == ["asked", "declined"]


async def test_log_blocked_order_names_the_check():
    async with make_client() as c:
        await call(c, "place_order", **{**AAPL, "qty": 500})
    (blocked,) = decisions()
    assert blocked["outcome"] == "blocked"
    assert "exposure" in [c["check"] for c in blocked["checks"] if c["result"] == "block"]


async def test_log_broker_error(monkeypatch):
    def fail(self, **order):
        raise ConnectionError("timeout")

    monkeypatch.setattr("mock.mock_provider.MockAlpacaClient.place_order", fail)
    async with make_client() as c:
        assert "Broker error" in (await call(c, "place_order", **AAPL))["error"]
    assert decisions()[-1]["outcome"] == "failed"


async def test_log_reason_and_model():
    agent = {"model": "claude-test", "message_id": "msg_1", "user_message": "buy 10 AAPL"}
    async with make_client() as c:
        await c.call_tool("place_order", AAPL, meta={"agent": agent})
    for d in decisions():
        assert d["reason_given"] == "user asked"
        assert d["agent"] == agent


async def test_log_unknown_model_for_other_clients():
    async with make_client() as c:
        await call(c, "place_order", **AAPL)
    assert decisions()[-1]["agent"] is None


def test_server_gets_our_environment(monkeypatch):
    monkeypatch.setenv("STATE_DIR", "/some/folder")
    assert cli_agent._server_params(mock=True).env["STATE_DIR"] == "/some/folder"
    assert webapp._server_params().env["STATE_DIR"] == "/some/folder"


# ── Daily loss and circuit breaker ────────────────────────────────────────────

async def test_daily_loss_blocks_buys_but_not_sells(monkeypatch):
    monkeypatch.setitem(mock_provider._ACCOUNT, "last_equity", 110_000.0)  # down 7.8% today
    async with make_client() as c:
        assert "Daily loss" in (await call(c, "place_order", **AAPL))["error"]
        assert "error" not in await call(c, "place_order", **{**AAPL, "side": "sell"})


async def test_spy_drop_warns_on_buys(monkeypatch):
    monkeypatch.setattr(mock_provider.MockAlpacaClient, "get_daily_change", lambda self, symbol: -0.06)
    asked = []
    async with make_client(asked=asked) as c:
        assert "error" not in await call(c, "place_order", **AAPL)
    assert "SPY is down 6.0%" in asked[0]
