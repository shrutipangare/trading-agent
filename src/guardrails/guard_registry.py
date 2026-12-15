"""
Wires all 5 guardrail layers into a single callable pipeline
All MCP tools and the CLI agent call through this registry
"""
from __future__ import annotations

from src.guardrails.input_guard import GuardResult, check_input
from src.guardrails.llm_guard import sanitize_news, harden_system_prompt
from src.guardrails.tool_guard import validate_order_params, validate_symbol
from src.guardrails.execution_guard import ExecutionGuard
from src.guardrails.output_guard import validate_confirmation, check_post_trade_exposure


class GuardRegistry:
    def __init__(self, state_manager) -> None:
        self._execution = ExecutionGuard(state_manager)

    # Layer 1 — input
    def check_user_input(self, message: str) -> GuardResult:
        return check_input(message)

    # Layer 2 — LLM context
    def sanitize_news(self, news: list[dict]) -> list[dict]:
        return sanitize_news(news)

    def harden_system_prompt(self, base: str) -> str:
        return harden_system_prompt(base)

    # Layer 3 — tool params
    def validate_symbol(self, symbol: str) -> GuardResult:
        return validate_symbol(symbol)

    def validate_order_params(self, **kwargs) -> GuardResult:
        return validate_order_params(**kwargs)

    # Layer 4 — execution
    def check_execution(
        self, symbol: str, qty: float, side: str, estimated_value: float, portfolio_value: float
    ) -> GuardResult:
        return self._execution.check_all(symbol, qty, side, estimated_value, portfolio_value)

    def check_duplicate(self, order: dict) -> GuardResult:
        return self._execution.check_duplicate(order)

    def check_exposure(self, **kwargs) -> GuardResult:
        return self._execution.check_exposure(**kwargs)

    def check_daily_loss(self, side: str, equity: float, last_equity: float) -> GuardResult:
        return self._execution.check_daily_loss(side, equity, last_equity)

    def check_circuit_breaker(self, side: str, spy_change: float) -> GuardResult:
        return self._execution.check_circuit_breaker(side, spy_change)

    # Layer 5 — output
    def validate_confirmation(self, order: dict) -> GuardResult:
        return validate_confirmation(order)

    def check_post_trade_exposure(self, new_position_value: float, portfolio_value: float, symbol: str) -> GuardResult:
        return check_post_trade_exposure(new_position_value, portfolio_value, symbol)
