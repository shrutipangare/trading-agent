# TradingAgent

MCP-native conversational paper trading agent with FinBERT sentiment analysis.

> **"Buy 10 AAPL if it drops below $200 today"** — type it, the agent handles the rest.

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    CLI Agent  (REPL)                        │
│         Claude API · manual agentic loop · auto transcripts │
└───────────────────────────┬─────────────────────────────────┘
                            │  MCP (stdio)
┌───────────────────────────▼─────────────────────────────────┐
│                   FastMCP Server (20 tools)                 │
└────┬──────────────┬──────────────┬────────────┬─────────────┘
     │              │              │            │
┌────▼────┐  ┌──────▼─────┐ ┌─────▼──────┐ ┌──▼──────────┐
│ trading │  │  market    │ │ sentiment  │ │  watchlist  │
│   mcp   │  │  data mcp  │ │    mcp     │ │    mcp      │
│ 8 tools │  │  5 tools   │ │ (FinBERT)  │ │  4 tools    │
└────┬────┘  └──────┬─────┘ └─────┬──────┘ └──┬──────────┘
     └──────────────┴─────────────┴────────────┘
                            │
              ┌─────────────▼──────────────┐
              │     Alpaca Paper API        │
              │  real trades · real data    │
              └─────────────┬──────────────┘
                            │
              ┌─────────────▼──────────────┐
              │    5-Layer Guardrail        │
              │  input → llm → tool →      │
              │  execution → output        │
              └─────────────┬──────────────┘
                            │
              ┌─────────────▼──────────────┐
              │      Alert Daemon           │
              │  polls prices every 30s     │
              │  fires conditional orders   │
              └────────────────────────────┘
```

## Quick Start

**No Alpaca account needed for mock mode.**

```bash
# 1. Install
uv sync --python /opt/homebrew/bin/python3.12

# 2. Configure
cp .env.example .env
# add ANTHROPIC_API_KEY to .env

# 3. Run (mock mode — no Alpaca keys needed)
uv run python -m agent.cli_agent --mock

# 4. Run (live paper trading)
# add ALPACA_API_KEY + ALPACA_SECRET_KEY to .env first
uv run python -m agent.cli_agent
```

## Example Conversation

```
You: what's my portfolio looking like
Agent: Portfolio — $101,432.20 total (+1.4% today)
  TSLA  15 shares  $248.20  +$190.50  (+5.4%)
  NVDA   5 shares  $134.50  -$43.00   (-6.0%)
  Cash  $94,890.50 available

You: what's the sentiment on NVDA right now
Agent: NVDA Sentiment (last 4h): BEARISH — score -0.41
  Top drivers:
  • "Analyst cuts NVDA target to $125" (negative, -0.81)
  • "Nvidia faces rising competition in AI chips" (negative, -0.62)

You: buy 10 AAPL if it drops below $200 today
Agent: Day Limit Buy Preview [PAPER TRADING — NO REAL MONEY]
  10 shares AAPL · Limit @ $200.00
  AAPL currently: $212.95
  Expires: 4:00 PM ET today · Max cost: $2,000.00
  Confirm? (yes/no)

You: yes
Agent: Order placed (ID: abc-12345)
  Limit buy active — AAPL will be purchased automatically if price hits $200.
  [PAPER TRADING — NO REAL MONEY]
```

## Tools (20 total)

| Server | Tools |
|--------|-------|
| **trading-mcp** | `get_account`, `get_positions`, `get_orders`, `place_order`, `cancel_order`, `cancel_all_orders`, `get_portfolio_history`, `get_asset_info` |
| **market-data-mcp** | `get_quote`, `get_bars`, `get_news`, `get_market_status`, `search_symbol` |
| **sentiment-mcp** | `get_sentiment`, `get_market_mood`, `explain_sentiment` |
| **watchlist-mcp** | `set_price_alert`, `get_active_alerts`, `cancel_alert`, `get_trade_history` |

## Safety

5-layer guardrail pipeline that runs on every order:

| Layer | What it catches |
|-------|-----------------|
| Input guard | Prompt injection patterns in user messages |
| LLM guard | Injected instructions in news headlines; hardens system prompt |
| Tool guard | Invalid symbols, negative qty, missing required prices, sanity checks |
| Execution guard | Position size > 20% portfolio, daily loss limit, velocity limit, wash trades, circuit breaker |
| Output guard | Broker rejections, post-trade concentration warnings |

The `place_order` tool enforces `confirm=False` (preview) before `confirm=True` (execute). No order reaches the broker without an explicit user confirmation.

## FinBERT as a Production Service

`src/models/finbert.py` promotes FinBERT from a standalone script to a production-grade callable service:

- **Singleton pattern** — model loaded once, reused across all tool calls
- **Lazy loading** — model not loaded until first inference request
- **Double-checked locking** — thread-safe under concurrent requests
- **Device auto-detection** — CUDA → Apple MPS → CPU, no config needed
- **Batch inference** — auto-chunks large news lists to avoid OOM

## Project Structure

```
trading-agent/
├── agent/cli_agent.py          # conversational REPL + agentic loop
├── src/
│   ├── server.py               # FastMCP server — registers all tools
│   ├── models/finbert.py       # FinBERT singleton service
│   ├── clients/alpaca_client.py
│   ├── state_manager.py        # persistent alerts + trade history
│   ├── alert_daemon.py         # background price monitor
│   ├── guardrails/             # 5-layer guardrail pipeline
│   └── tools/                  # 4 MCP tool modules
├── mock/mock_provider.py       # full demo without API keys
├── tests/                      # 22 tests (guardrails + sentiment)
└── transcripts/                # auto-saved session logs
```

## Tests

```bash
uv sync --extra dev
uv run pytest tests/ -v
# 22 passed
```

## Docker

```bash
docker-compose up
```

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `ANTHROPIC_API_KEY` | Yes | Claude API key |
| `ALPACA_API_KEY` | No (mock works without) | Alpaca paper trading key |
| `ALPACA_SECRET_KEY` | No (mock works without) | Alpaca paper trading secret |
| `MAX_ORDER_PCT` | No (default 0.20) | Max single order as % of portfolio |
| `DAILY_LOSS_LIMIT` | No (default -0.05) | Halt buys if day P&L drops below this |
| `VELOCITY_LIMIT` | No (default 10) | Max orders per hour |
