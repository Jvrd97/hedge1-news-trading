from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide settings loaded from env."""

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    database_url: str = Field(
        default="postgresql+asyncpg://hedge1:hedge1@localhost:5432/hedge1",
        description="Async SQLAlchemy DSN.",
    )
    log_level: str = Field(default="INFO")
    current_api_key: str | None = Field(default=None, description="Currents API key.")
    qwen_model: str = Field(default="qwen2.5:3b", description="Qwen model name for analysis.")
    qwen_relevance_threshold: float = Field(
        default=0.6,
        description="Minimum relevance score from Qwen for a news item to be considered a signal.",
    )
    ollama_url: str = Field(
        default="http://localhost:11434",
        description="Base URL for Ollama LLM hosting.",
    )
    capital_com_api_key: str | None = Field(
        default=None,
        description=(
            "Capital.com API key. If not set, skip all Capital interactions "
            "(quotes, orders)."
        ),
    )
    capital_com_identifier: str | None = Field(
        default=None,
        description="Capital.com login identifier (usually email). None disables Phase 3.",
    )
    capital_com_password: SecretStr | None = Field(
        default=None,
        description="Capital.com account password.",
    )
    capital_com_base_url: str = Field(
        default="https://demo-api-capital.backend-capital.com",
        description="Capital.com REST base URL. Live = https://api-capital.backend-capital.com.",
    )
    allow_hedging_mode: bool = Field(
        default=False,
        description="Bypass the hedgingMode-OFF refusal. Default False = refuse hedging accounts.",
    )
    capital_com_mode: Literal["demo", "live"] = Field(
        default="demo",
        description="Trading mode. `live` requires `live_trading_confirmed=True` (ADR-0018).",
    )
    live_trading_confirmed: bool = Field(
        default=False,
        description=(
            "Require this to be true before any real orders are placed, "
            "as an extra safety measure."
        ),
    )
    openai_api_key: str | None = Field(
        default=None,
        description="OpenAI API key for GPT-4o analysis step. If None, LLM analysis is skipped.",
    )
    daily_llm_budget_usd: float = Field(
        default=1.0,
        description="Maximum USD spend on LLM calls per calendar day.",
    )
    max_position_pct: Decimal = Field(
        default=Decimal("0.02"),
        description="Maximum fraction of account equity to risk per trade (e.g. 0.02 = 2%).",
    )
    analysis_openai_concurrency: int = Field(
        default=8,
        description=(
            "Max in-flight OpenAI calls (filter fallback + classifier + "
            "synthesizer) during the parallel analysis wave."
        ),
    )
    analysis_qwen_concurrency: int = Field(
        default=4,
        description=(
            "Max in-flight Qwen filter calls during the parallel analysis wave. "
            "Ollama is typically a single local process, so this defaults lower."
        ),
    )
    # Engine pool sizing. SQLAlchemy defaults are 5 + 10 overflow which the
    # parallel analysis wave exhausts the moment a tick has more unanalyzed
    # news than the pool can hold (each per-news coroutine opens its own
    # session). Bumped to comfortably exceed
    # analysis_openai_concurrency + analysis_qwen_concurrency + dashboard
    # request load with headroom.
    db_pool_size: int = Field(
        default=20,
        description="Engine pool_size — base connections kept open.",
    )
    db_max_overflow: int = Field(
        default=30,
        description="Engine max_overflow — extra connections on demand.",
    )
    # Belt-and-suspenders bound on how many wave-1 coroutines may hold a
    # DB session simultaneously. Even if the pool is enormous, this prevents
    # the analysis wave from starving dashboard requests sharing the engine.
    analysis_db_concurrency: int = Field(
        default=15,
        description=(
            "Max in-flight DB sessions inside the analysis wave. Must be"
            " <= db_pool_size + db_max_overflow with headroom for the"
            " dashboard."
        ),
    )

    @model_validator(mode="after")
    def _enforce_dual_flag_for_live(self) -> Settings:
        """ADR-0018: live trading needs both env flags set together."""
        if self.capital_com_mode == "live" and not self.live_trading_confirmed:
            raise ValueError(
                "Live trading requires both CAPITAL_COM_MODE=live AND "
                "LIVE_TRADING_CONFIRMED=true (ADR-0018)."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# Module-level instance for convenient imports; `get_settings()` is the cached accessor.
settings = Settings()
