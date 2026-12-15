"""
Web interface for TradingAgent.
Exposes a chat UI over HTTP + WebSocket. Set DEMO_CODE to share it with others.

Run:  uv run python -m src.webapp [--mock]
      ngrok http 8000
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import traceback
import uuid
from contextlib import suppress
from pathlib import Path

import anthropic
from fastapi import FastAPI, WebSocket
from fastapi.responses import HTMLResponse

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import ElicitResult

from src.alert_daemon import APP_ONLY_TOOLS, watch_alerts
from src.config import settings
from src.guardrails.input_guard import check_input
from src.guardrails.llm_guard import harden_system_prompt
from src.visitors import Visitor, log_in, people

# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(title="TradingAgent")
MOCK = "--mock" in sys.argv
MAX_STEPS = 10  # Claude calls per message, so one message cannot run up a large bill
_online: set[WebSocket] = set()

# ── System prompt ─────────────────────────────────────────────────────────────

_BASE = """You are TradingAgent, a conversational paper trading assistant.

You help users manage their paper trading portfolio through natural conversation.

Available capabilities:
- Account balance, positions, open orders
- Real-time quotes and OHLCV price history
- Place / cancel orders (market, limit, stop, stop_limit)
- News sentiment analysis via FinBERT (get_sentiment, explain_sentiment)
- Set price alerts and conditional orders
- Trade history

RULES — follow these exactly:
1. Call place_order once per order. The server asks the user to approve it and
   only returns after they answer. If it returns an order ID, the user already
   approved it and it was placed: never say it is awaiting approval
2. If place_order returns an error, report it. Never retry a declined or blocked order
3. Before any BUY order, call get_sentiment to surface relevant news risk
4. If the user mentions a company name, call search_symbol to confirm the ticker
5. Format dollar values as $X,XXX.XX
6. The page already shows that this is practice money, the user's account, holdings,
   orders and alerts. Do not repeat them unless the user asks

HOW TO WRITE:
- Like a good broker on the phone: plain, short sentences that answer the question first
- No emoji, no headings, no bold labels, no horizontal lines, no exclamation marks
- Use a table only to compare three or more things, otherwise write a sentence
- Do not list what you can do or end with an offer to help, unless asked
- Never mention tool names, FinBERT or the server
"""

SYSTEM_PROMPT = harden_system_prompt(_BASE)


# ── MCP helpers ───────────────────────────────────────────────────────────────

def _server_params(visitor: Visitor | None = None) -> StdioServerParameters:
    args = ["-m", "src.server"]
    if MOCK:
        args.append("--mock")
    # By default MCP passes only a few env vars on, so STATE_DIR, REDIS_URL etc. would be lost
    env = dict(os.environ)
    if visitor:
        env["STATE_DIR"] = str(visitor.folder)
    return StdioServerParameters(command=sys.executable, args=args, env=env)


def _text(mcp_result) -> str:
    if not mcp_result.content:
        return "Done."
    return "\n".join(
        c.text if hasattr(c, "text") else str(c)
        for c in mcp_result.content
    )


# ── Routes ────────────────────────────────────────────────────────────────────

@app.get("/")
async def index():
    html = (Path(__file__).parent / "static" / "index.html").read_text()
    return HTMLResponse(html)


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()

    if not settings.anthropic_api_key:
        await websocket.send_json({
            "type": "error",
            "content": "ANTHROPIC_API_KEY not set in .env"
        })
        await websocket.close()
        return

    visitor = None
    if settings.demo_code:
        visitor = await log_in(websocket)
        if visitor is None:
            with suppress(RuntimeError):  # the page hangs up first while it shows the login form
                await websocket.close()
            return
        if len(_online) >= settings.max_visitors:
            await websocket.send_json({
                "type": "error", "content": "Too many people are using this right now. Try again in a few minutes."
            })
            await websocket.close()
            return

    _online.add(websocket)
    try:
        await chat(websocket, visitor)
    finally:
        _online.discard(websocket)


async def chat(websocket: WebSocket, visitor: Visitor | None) -> None:
    llm = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    chats: asyncio.Queue[str | None] = asyncio.Queue()
    questions: dict[str, asyncio.Future] = {}  # approval questions waiting for an answer
    busy = asyncio.Lock()

    async def read_browser() -> None:
        """The only reader of the socket. Keeps approval answers apart from chat messages."""
        try:
            while True:
                msg = await websocket.receive_json()
                if msg["type"] == "chat":
                    chats.put_nowait(msg["content"])
                elif msg["type"] == "answer":
                    question = questions.get(msg["id"])
                    if question and not question.done():
                        question.set_result(msg["approved"])
        except Exception:
            pass  # browser closed
        finally:
            for question in questions.values():
                if not question.done():
                    question.set_result(None)
            chats.put_nowait(None)

    def save(event: str, **data) -> None:
        if visitor:
            visitor.save(event, **data)

    async def notify(text: str) -> None:
        save("alert", content=text)
        await websocket.send_json({"type": "alert", "content": text})
        await send_account()

    async def send_account() -> None:
        """Fill the account panel. Goes straight to the server, so it costs no Claude credit."""
        panel = {}
        for part, tool, args in (
            ("account", "get_account", {}), ("positions", "get_positions", {}),
            ("trades", "get_trade_history", {"limit": 10}), ("alerts", "get_active_alerts", {}),
        ):
            result = await session.call_tool(tool, args)
            if result.isError:
                return  # keep showing the last numbers
            panel[part] = result.structuredContent.get("result", result.structuredContent)
        await websocket.send_json({"type": "account", **panel})

    async def ask_user(context, params) -> ElicitResult:
        """The server wants approval: ask the person, not the model."""
        question_id = uuid.uuid4().hex
        questions[question_id] = asyncio.get_running_loop().create_future()
        try:
            await websocket.send_json(
                {"type": "confirm", "id": question_id, "content": params.message,
                 "timeout": settings.approval_timeout})
            approved = None if reader.done() else await questions[question_id]
        except Exception:
            approved = None
        finally:
            del questions[question_id]
        if approved is None:  # browser closed
            return ElicitResult(action="cancel")
        if approved is True:
            return ElicitResult(action="accept", content={"value": True})
        return ElicitResult(action="decline")

    reader = asyncio.create_task(read_browser())

    async with stdio_client(_server_params(visitor)) as (read, write):
        async with ClientSession(read, write, elicitation_callback=ask_user) as session:
            await session.initialize()
            tools_result = await session.list_tools()
            tools = [
                {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": t.inputSchema,
                }
                for t in tools_result.tools if t.name not in APP_ONLY_TOOLS
            ]

            # send ready signal with tool count
            await websocket.send_json({
                "type": "ready",
                "tools": len(tools),
                "mode": "MOCK" if MOCK else "PAPER TRADING",
                "name": visitor.name if visitor else None,
            })

            messages: list[dict] = []
            alerts = asyncio.create_task(watch_alerts(session, notify, busy))

            try:
                await send_account()
                while True:
                    try:
                        idle_timeout = settings.idle_timeout if visitor else None
                        user_input = await asyncio.wait_for(chats.get(), idle_timeout)
                    except TimeoutError:
                        await websocket.send_json({
                            "type": "error", "content": "Nothing happened for a while, so this was disconnected."
                        })
                        break
                    if user_input is None:  # browser closed
                        break
                    if not user_input.strip():
                        continue

                    if visitor:
                        user_input = user_input[:2000]
                    save("message", content=user_input)
                    input_check = check_input(user_input)
                    refusal = None if input_check.passed else input_check.message
                    if visitor and not refusal:
                        refusal = visitor.use_message()
                    if refusal:
                        save("refused", content=refusal)
                        await websocket.send_json({"type": "error", "content": refusal})
                        continue

                    messages.append({"role": "user", "content": user_input})

                    async with busy:
                        # agentic loop
                        for _ in range(MAX_STEPS):
                            await websocket.send_json({"type": "thinking"})

                            response = await llm.messages.create(
                                model="claude-sonnet-4-6",
                                max_tokens=4096,
                                system=SYSTEM_PROMPT,
                                tools=tools,
                                messages=messages,
                            )
                            messages.append({"role": "assistant", "content": response.content})

                            if response.stop_reason == "end_turn":
                                reply = "".join(
                                    b.text for b in response.content
                                    if hasattr(b, "text")
                                )
                                save("reply", content=reply)
                                await websocket.send_json({"type": "reply", "content": reply})
                                await send_account()
                                break

                            if response.stop_reason == "tool_use":
                                tool_results = []
                                for block in response.content:
                                    if block.type != "tool_use":
                                        continue
                                    # notify UI which tool is running
                                    await websocket.send_json({
                                        "type": "tool_call",
                                        "tool": block.name,
                                    })
                                    result = await session.call_tool(
                                        block.name, block.input,
                                        # facts for the decision log, which the model can't set
                                        meta={"agent": {
                                            "model": response.model,
                                            "message_id": response.id,
                                            "user_message": user_input,
                                        }},
                                    )
                                    save("tool", tool=block.name, input=block.input, result=_text(result))
                                    tool_results.append({
                                        "type": "tool_result",
                                        "tool_use_id": block.id,
                                        "content": _text(result),
                                    })
                                messages.append({"role": "user", "content": tool_results})
                            else:
                                raise RuntimeError(f"Claude stopped early: {response.stop_reason}")
                        else:
                            raise RuntimeError(f"Stopped after {MAX_STEPS} steps")

            except Exception as e:
                if reader.done():  # the page was closed or refreshed, nothing went wrong
                    return
                traceback.print_exc()
                # visitors should not see internal details
                message = "Something went wrong. Refresh to start again." if visitor else str(e)
                try:
                    await websocket.send_json({"type": "error", "content": message})
                except Exception:
                    pass
            finally:
                alerts.cancel()
                reader.cancel()


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    import uvicorn

    if settings.demo_code and not MOCK:
        sys.exit("DEMO_CODE only works with --mock: visitors would trade on your Alpaca account.")
    if settings.demo_code:
        try:
            people()
        except ValueError as e:
            sys.exit(str(e))
    # Without an access code, only this computer can open the app
    host = "0.0.0.0" if settings.demo_code else "127.0.0.1"
    uvicorn.run("src.webapp:app", host=host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
