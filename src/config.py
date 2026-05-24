from pathlib import Path
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # Alpaca (paper trading)
    alpaca_api_key: str = ""
    alpaca_secret_key: str = ""
    alpaca_base_url: str = "https://paper-api.alpaca.markets"

    # Anthropic
    anthropic_api_key: str = ""

    # FinBERT
    finbert_model: str = "ProsusAI/finbert"

    # Safety guard thresholds
    max_order_pct: float = 0.20       # max single order as % of portfolio
    daily_loss_limit: float = -0.05   # halt buys if day P&L drops below this
    velocity_limit: int = 10          # max orders per hour
    wash_trade_window: int = 300      # seconds — flag buy+sell of same ticker

    # Redis — sentiment result cache (graceful degradation if unavailable)
    redis_url: str = "redis://localhost:6379"

    # Persistent state directory
    state_dir: Path = Path.home() / ".trading-agent"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
settings.state_dir.mkdir(exist_ok=True)
