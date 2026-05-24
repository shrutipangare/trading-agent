"""
Web interface for TradingAgent.
Exposes a chat UI over HTTP + WebSocket so it can be shared via ngrok.

Run:  uv run python -m src.webapp [--mock]
      ngrok http 8000
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import anthropic
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from src.config import settings
from src.guardrails.llm_guard import harden_system_prompt

# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(title="TradingAgent")
MOCK = "--mock" in sys.argv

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
1. ALWAYS call place_order with confirm=False first to show a preview
2. Only set confirm=True when the user says 'yes', 'confirm', or 'go ahead'
3. Before any BUY order, call get_sentiment to surface relevant news risk
4. If the user mentions a company name, call search_symbol to confirm the ticker
5. Format dollar values as $X,XXX.XX
6. Always display the [PAPER TRADING — NO REAL MONEY] watermark with order confirmations
7. Keep responses concise — users are watching a live market
8. Use markdown tables and bullet points for structured data
"""

SYSTEM_PROMPT = harden_system_prompt(_BASE)


# ── MCP helpers ───────────────────────────────────────────────────────────────

def _server_params() -> StdioServerParameters:
    args = ["-m", "src.server"]
    if MOCK:
        args.append("--mock")
    return StdioServerParameters(command=sys.executable, args=args)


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

    llm = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    async with stdio_client(_server_params()) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools_result = await session.list_tools()
            tools = [
                {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": t.inputSchema,
                }
                for t in tools_result.tools
            ]

            # send ready signal with tool count
            await websocket.send_json({
                "type": "ready",
                "tools": len(tools),
                "mode": "MOCK" if MOCK else "PAPER TRADING",
            })

            messages: list[dict] = []

            try:
                while True:
                    user_input = await websocket.receive_text()
                    if not user_input.strip():
                        continue

                    messages.append({"role": "user", "content": user_input})

                    # agentic loop
                    while True:
                        await websocket.send_json({"type": "thinking"})

                        response = llm.messages.create(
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
                            await websocket.send_json({"type": "reply", "content": reply})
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
                                result = await session.call_tool(block.name, block.input)
                                tool_results.append({
                                    "type": "tool_result",
                                    "tool_use_id": block.id,
                                    "content": _text(result),
                                })
                            messages.append({"role": "user", "content": tool_results})
                        else:
                            break

            except WebSocketDisconnect:
                pass
            except Exception as e:
                try:
                    await websocket.send_json({"type": "error", "content": str(e)})
                except Exception:
                    pass


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    import uvicorn
    uvicorn.run("src.webapp:app", host="0.0.0.0", port=8000, reload=False)


if __name__ == "__main__":
    main()
