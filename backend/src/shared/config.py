from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Process-wide settings loaded from env."""

    model_config = SettingsConfigDict(
        env_file=None,
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql+asyncpg://hedge1:hedge1@localhost:5432/hedge1",
        description="Async SQLAlchemy DSN.",
    )
    log_level: str = Field(default="INFO")
    gdelt_query: str = Field(
        default='("S&P 500" OR "SPY ETF")',
        description="Query string sent to the GDELT 2.0 DOC API.",
    )
    openai_api_key: str = Field(default="", description="OpenAI API key for GPT-4o calls.")
    ollama_url: str = Field(
        default="http://localhost:11434",
        description="Base URL for the Ollama API.",
    )
    qwen_model: str = Field(
        default="qwen2.5:3b-instruct",
        description="Ollama model name for the relevance filter.",
    )
    qwen_relevance_threshold: float = Field(
        default=0.6,
        description="Min Qwen confidence to treat news as relevant.",
    )
    daily_llm_budget_usd: float = Field(
        default=1.0,
        description="Max daily GPT spend in USD. Qwen is free (local).",
    )

    capital_com_api_key: str | None = Field(
        default=None,
        description="X-CAP-API-KEY header for Capital.com REST. None disables Phase 3.",
    )
    capital_com_identifier: str | None = Field(
        default=None,
        description="Capital.com login identifier (usually email).",
    )
    capital_com_password: SecretStr | None = Field(
        default=None,
        description="Capital.com account password.",
    )
    capital_com_base_url: str = Field(
        default="https://demo-api-capital.backend-capital.com",
        description="Capital.com REST base URL. Live = https://api-capital.backend-capital.com.",
    )
    capital_com_mode: Literal["demo", "live"] = Field(
        default="demo",
        description="Trading mode. `live` requires `live_trading_confirmed=True` (ADR-0018).",
    )
    live_trading_confirmed: bool = Field(
        default=False,
        description="Second flag required to activate live trading (ADR-0018).",
    )
    allow_hedging_mode: bool = Field(
        default=False,
        description="Bypass the hedgingMode-OFF refusal. Default False = refuse hedging accounts.",
    )
    max_position_pct: Decimal = Field(
        default=Decimal("10.0"),
        description="Max share of account equity per position, used by risk sizing (4c).",
    )

    @model_validator(mode="after")
    def _enforce_dual_flag_for_live(self) -> Settings:
        if self.capital_com_mode == "live" and not self.live_trading_confirmed:
            raise ValueError(
                "Live trading requires both CAPITAL_COM_MODE=live AND "
                "LIVE_TRADING_CONFIRMED=true (ADR-0018)."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
