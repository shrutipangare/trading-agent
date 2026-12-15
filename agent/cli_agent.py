"""
Conversational REPL — manual agentic loop over the MCP server

Flow:
  1. Spawn src/server.py as a subprocess (stdio transport)
  2. Discover all tools from the MCP server
  3. Pass tools + user message to Claude API
  4. When Claude returns tool_use blocks, call MCP server to execute them
  5. Feed results back to Claude; repeat until stop_reason == end_turn
  6. Auto-save transcript to transcripts/
"""
from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
import termios
from datetime import datetime
from pathlib import Path

import anthropic
from mcp import ClientSession, StdioServerParameters
from mcp.types import ElicitResult
from mcp.client.stdio import stdio_client
from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.panel import Panel
from rich.text import Text

from src.alert_daemon import APP_ONLY_TOOLS, watch_alerts
from src.config import settings
from src.guardrails.input_guard import check_input
from src.guardrails.llm_guard import harden_system_prompt

console = Console()

PROMPT = "[bold cyan]You:[/bold cyan] "
TRANSCRIPT_DIR = Path("transcripts")
TRANSCRIPT_DIR.mkdir(exist_ok=True)

_BASE_SYSTEM_PROMPT = """You are TradingAgent, a conversational paper trading assistant.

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
6. Always display the [PAPER TRADING — NO REAL MONEY] watermark with order confirmations
7. Keep responses concise — users are watching a live market
"""

SYSTEM_PROMPT = harden_system_prompt(_BASE_SYSTEM_PROMPT)


def _server_params(mock: bool) -> StdioServerParameters:
    args = ["-m", "src.server"]
    if mock:
        args.append("--mock")
    # By default MCP passes only a few env vars on, so STATE_DIR, REDIS_URL etc. would be lost
    return StdioServerParameters(command=sys.executable, args=args, env=dict(os.environ))


def _tool_result_content(mcp_result) -> str:
    """Serialize MCP tool result content to a string for the Anthropic API."""
    if not mcp_result.content:
        return "Tool executed successfully."
    return "\n".join(
        c.text if hasattr(c, "text") else str(c)
        for c in mcp_result.content
    )


async def read_line(prompt: str) -> str:
    """Wait for a typed line without freezing the app, so alerts can still appear."""
    if not sys.stdin.isatty():
        return console.input(prompt)

    console.print(prompt, end="")
    loop = asyncio.get_running_loop()
    line = loop.create_future()

    def on_enter() -> None:
        loop.remove_reader(sys.stdin)
        line.set_result(sys.stdin.readline())

    loop.add_reader(sys.stdin, on_enter)
    text = await line
    if not text:  # Ctrl+D
        raise EOFError
    return text


async def run(mock: bool, transcript: list[dict]) -> None:
    # asyncio takes over Ctrl+C, which would leave our input prompts stuck. Take it back
    signal.signal(signal.SIGINT, signal.default_int_handler)

    api_key = settings.anthropic_api_key or None   # None → SDK reads ANTHROPIC_API_KEY from env
    if not api_key:
        console.print("[red]Error:[/red] ANTHROPIC_API_KEY is not set.\n"
                      "Add it to [bold].env[/bold]: ANTHROPIC_API_KEY=sk-ant-...")
        console.print("Get your key at: [link]https://console.anthropic.com/settings/keys[/link]")
        return
    client = anthropic.Anthropic(api_key=api_key)

    status = console.status("[dim]thinking...[/dim]", spinner="dots")

    thinking = False
    busy = asyncio.Lock()

    async def notify(text: str) -> None:
        console.print(f"\n[yellow]{escape(text)}[/yellow]")
        console.print(PROMPT, end="")

    async def ask_user(context, params) -> ElicitResult:
        """The server wants approval: ask the person, not the model."""
        status.stop()
        if sys.stdin.isatty():  # drop anything typed before the question appeared
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
        console.print(Panel(Text(params.message), title="Approve order?", style="yellow"))
        try:
            answer = console.input("[bold yellow]yes/no:[/bold yellow] ")
        except (EOFError, KeyboardInterrupt):
            answer = "no"
        if thinking:
            status.start()
        if answer.strip().lower() in ("yes", "y"):
            return ElicitResult(action="accept", content={"value": True})
        return ElicitResult(action="decline")

    async with stdio_client(_server_params(mock)) as (read, write):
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

            mode = "MOCK MODE" if mock else "PAPER TRADING"
            style = "bold yellow" if mock else "bold green"
            console.print(Panel(
                Text(f"TradingAgent — {mode}", style=style),
                subtitle=f"[dim]{len(tools)} tools loaded · type 'exit' to quit[/dim]",
            ))
            console.print()

            messages: list[dict] = []
            alerts = asyncio.create_task(watch_alerts(session, notify, busy))

            while True:
                try:
                    user_input = (await read_line(PROMPT)).strip()
                except (EOFError, KeyboardInterrupt):
                    break

                if user_input.lower() in ("exit", "quit", "q", ":q"):
                    break
                if not user_input:
                    continue

                input_check = check_input(user_input)
                if not input_check.passed:
                    console.print(f"[red]{input_check.message}[/red]\n")
                    continue

                messages.append({"role": "user", "content": user_input})
                transcript.append({
                    "role": "user", "content": user_input,
                    "ts": datetime.now().isoformat(),
                })

                async with busy:
                    # Agentic loop — keep calling Claude until it stops requesting tools
                    with status:
                        thinking = True
                        while True:
                            response = client.messages.create(
                                model="claude-sonnet-4-6",
                                max_tokens=4096,
                                system=SYSTEM_PROMPT,
                                tools=tools,
                                messages=messages,
                            )

                            messages.append({"role": "assistant", "content": response.content})

                            if response.stop_reason == "end_turn":
                                reply = "".join(
                                    b.text for b in response.content if hasattr(b, "text")
                                )
                                break

                            if response.stop_reason == "tool_use":
                                tool_results = []
                                for block in response.content:
                                    if block.type == "tool_use":
                                        mcp_result = await session.call_tool(
                                            block.name, block.input,
                                            # facts for the decision log, which the model can't set
                                            meta={"agent": {
                                                "model": response.model,
                                                "message_id": response.id,
                                                "user_message": user_input,
                                            }},
                                        )
                                        tool_results.append({
                                            "type": "tool_result",
                                            "tool_use_id": block.id,
                                            "content": _tool_result_content(mcp_result),
                                        })
                                messages.append({"role": "user", "content": tool_results})
                            else:
                                reply = "(unexpected stop reason)"
                                break

                thinking = False

                console.print()
                console.print("[bold magenta]Agent:[/bold magenta]")
                console.print(Markdown(reply))
                console.print()

                transcript.append({
                    "role": "assistant", "content": reply,
                    "ts": datetime.now().isoformat(),
                })

            alerts.cancel()


def save_transcript(transcript: list[dict], session_start: datetime) -> None:
    if not transcript:
        return
    fname = TRANSCRIPT_DIR / f"session_{session_start.strftime('%Y%m%d_%H%M%S')}.json"
    with open(fname, "w") as f:
        json.dump(transcript, f, indent=2, default=str)
    console.print(f"[dim]Transcript saved → {fname}[/dim]")


def main() -> None:
    transcript: list[dict] = []
    session_start = datetime.now()
    try:
        asyncio.run(run("--mock" in sys.argv, transcript))
    except* KeyboardInterrupt:  # except* because the MCP client may wrap it in a group
        console.print("\n[dim]Stopped.[/dim]")
    finally:
        save_transcript(transcript, session_start)  # even after Ctrl+C or a crash


if __name__ == "__main__":
    main()
