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
    max_position_pct: float = 0.40    # max total holding in one symbol, incl. open orders
    daily_loss_limit: float = -0.05   # halt buys if day P&L drops below this
    spy_drop_warning: float = -0.05   # warn on buys if SPY is down more than this today
    velocity_limit: int = 10          # max orders per hour
    duplicate_window: int = 60        # seconds — block identical repeat orders
    approval_timeout: int = 120       # seconds — a later "yes" is refused, the price is out of date
    alert_poll_seconds: int = 30      # how often the apps check price alerts
    wash_trade_window: int = 300      # seconds — flag buy+sell of same ticker

    # Redis — sentiment result cache (graceful degradation if unavailable)
    redis_url: str = "redis://localhost:6379"

    # Shared demo — setting DEMO_CODE turns it on (see src/visitors.py)
    demo_code: str = ""                # who may enter, as Name:code,Name:code
    data_dir: Path = Path.home() / ".trading-agent-demo"
    messages_per_visitor: int = 30     # per day
    messages_per_day: int = 200        # per day, all visitors together
    max_visitors: int = 3              # online at once, each needs about 0.8 GB of memory
    idle_timeout: int = 900            # seconds — disconnect visitors who stop typing
    port: int = 8000

    # Persistent state directory
    state_dir: Path = Path.home() / ".trading-agent"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
settings.state_dir.mkdir(parents=True, exist_ok=True)
