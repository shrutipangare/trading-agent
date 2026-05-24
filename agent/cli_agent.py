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
import sys
from datetime import datetime
from pathlib import Path

import anthropic
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

from src.config import settings
from src.guardrails.llm_guard import harden_system_prompt

console = Console()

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
1. ALWAYS call place_order with confirm=False first to show a preview
2. Only set confirm=True when the user says 'yes', 'confirm', or 'go ahead'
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
    return StdioServerParameters(command=sys.executable, args=args)


def _tool_result_content(mcp_result) -> str:
    """Serialize MCP tool result content to a string for the Anthropic API."""
    if not mcp_result.content:
        return "Tool executed successfully."
    return "\n".join(
        c.text if hasattr(c, "text") else str(c)
        for c in mcp_result.content
    )


async def run(mock: bool = False) -> None:
    api_key = settings.anthropic_api_key or None   # None → SDK reads ANTHROPIC_API_KEY from env
    if not api_key:
        console.print("[red]Error:[/red] ANTHROPIC_API_KEY is not set.\n"
                      "Add it to [bold].env[/bold]: ANTHROPIC_API_KEY=sk-ant-...")
        console.print("Get your key at: [link]https://console.anthropic.com/settings/keys[/link]")
        return
    client = anthropic.Anthropic(api_key=api_key)

    async with stdio_client(_server_params(mock)) as (read, write):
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

            mode = "MOCK MODE" if mock else "PAPER TRADING"
            style = "bold yellow" if mock else "bold green"
            console.print(Panel(
                Text(f"TradingAgent — {mode}", style=style),
                subtitle=f"[dim]{len(tools)} tools loaded · type 'exit' to quit[/dim]",
            ))
            console.print()

            messages: list[dict] = []
            transcript: list[dict] = []
            session_start = datetime.now()

            while True:
                try:
                    user_input = console.input("[bold cyan]You:[/bold cyan] ").strip()
                except (EOFError, KeyboardInterrupt):
                    break

                if user_input.lower() in ("exit", "quit", "q", ":q"):
                    break
                if not user_input:
                    continue

                messages.append({"role": "user", "content": user_input})
                transcript.append({
                    "role": "user", "content": user_input,
                    "ts": datetime.now().isoformat(),
                })

                # Agentic loop — keep calling Claude until it stops requesting tools
                with console.status("[dim]thinking...[/dim]", spinner="dots"):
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
                                        block.name, block.input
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

                console.print()
                console.print("[bold magenta]Agent:[/bold magenta]")
                console.print(Markdown(reply))
                console.print()

                transcript.append({
                    "role": "assistant", "content": reply,
                    "ts": datetime.now().isoformat(),
                })

    fname = TRANSCRIPT_DIR / f"session_{session_start.strftime('%Y%m%d_%H%M%S')}.json"
    with open(fname, "w") as f:
        json.dump(transcript, f, indent=2, default=str)
    console.print(f"[dim]Transcript saved → {fname}[/dim]")


def main() -> None:
    asyncio.run(run(mock="--mock" in sys.argv))


if __name__ == "__main__":
    main()
