# [review:need-review] claude-accounts news-themes
# summary: every provider credential is a SecretStr; Claude CLI is the only LLM transport —
# account ladder (CLAUDE_OAUTH_TOKENS / CLAUDE_CONFIG_DIRS) and per-stage CLI models.
#          adds the news-fetch knobs (pages per term, per-tick request budget,
# category queries) and the per-tick analysis cap.
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Capital.com's real-money REST host; the demo host carries a `demo-` prefix.
_CAPITAL_COM_LIVE_HOST = "api-capital.backend-capital.com"


class Settings(BaseSettings):
    """Process-wide settings loaded from env."""

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    database_url: str = Field(
        default="postgresql+asyncpg://hedge1:hedge1@localhost:5432/hedge1",
        description="Async SQLAlchemy DSN.",
    )
    log_level: str = Field(default="INFO")
    basic_auth_user: str | None = Field(
        default=None,
        description=(
            "Username of the single shared HTTP Basic credential. Empty (the "
            "default) together with an empty password leaves the gate off, "
            "which is how tailnet-only access and `make dev` keep working."
        ),
    )
    basic_auth_password: SecretStr | None = Field(
        default=None,
        description=(
            "Password of the shared HTTP Basic credential. Both halves must be "
            "non-empty for the gate to engage. Basic Auth ships this value "
            "base64-encoded on every request — serve over HTTPS only."
        ),
    )
    credentials_master_key: SecretStr | None = Field(
        default=None,
        description=(
            "Fernet key that encrypts the credentials the operator enters in "
            "Settings (`api_credentials`). Required only once that table holds "
            "a value; a deployment running entirely on env credentials needs "
            "nothing here. Generate with `Fernet.generate_key()`. Losing it "
            "means clearing the stored credentials and entering them again."
        ),
    )
    current_api_key: SecretStr | None = Field(
        default=None, description="Currents API key. Env default; the stored row wins."
    )
    filter_relevance_threshold: float = Field(
        default=0.4,
        description=(
            "Minimum filter impact score for a news item to pass into stage-1"
            " classification. Read against the anchored impact scale in the"
            " filter prompt: 0.3 is background colour, 0.5 a real but modest"
            " driver. 0.4 sits between them — the filter is a coarse"
            " pre-cut, so marginal sector news still reaches the classifier"
            " while zero-impact clickbait does not. Recalibrated from the old"
            " 0.6, which read a confidence score on a different scale"
            " (run11-09)."
        ),
    )
    capital_com_api_key: SecretStr | None = Field(
        default=None,
        description=(
            "Capital.com API key. If not set, skip all Capital interactions "
            "(quotes, orders). Env default; the stored row wins."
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
    max_spread_pct: float = Field(
        default=0.02,
        description=(
            "Reject an instrument whose bid/ask spread exceeds this fraction of "
            "mid. BTTUSD sat at ~5% in run #11: the round trip cost more than any "
            "thesis could earn, yet a full consilium deliberated on it."
        ),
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
            "Require this to be true before any real orders are placed, as an extra safety measure."
        ),
    )
    consilium_coordinator_model: str = Field(
        default="opus",
        description=(
            "Claude CLI model (`--model`: an alias such as opus/sonnet/haiku "
            "or a full id) for the consilium coordinator seat. Only the seed: "
            "the stored consilium_settings row wins once saved."
        ),
    )
    consilium_analyst_model: str = Field(
        default="sonnet",
        description="Claude CLI model for the consilium analyst seat.",
    )
    consilium_critic_model: str = Field(
        default="opus",
        description=(
            "Claude CLI model for the consilium critic seat. The critic holds "
            "the veto in the aggregation rule (consilium-04)."
        ),
    )
    consilium_optimist_model: str = Field(
        default="sonnet",
        description=(
            "Claude CLI model for the consilium optimist seat. The seat argues "
            "the case for taking a trade, so that abstaining is a conclusion "
            "the table reaches rather than the only voice at it."
        ),
    )
    claude_cli_binary: str = Field(
        default="claude",
        description=(
            "Path to the Claude Code binary. Every LLM call in the system — "
            "filter, classifier, consilium, reports, chat — spawns it."
        ),
    )
    claude_oauth_tokens: SecretStr | None = Field(
        default=None,
        description=(
            "Comma-separated long-lived tokens, one per claude.ai account, in "
            "ladder order (claude-1, claude-2, claude-3). Each comes from "
            "`claude setup-token` run while that account is logged in. A usage "
            "limit on one account moves calls to the next. Empty: the CLI "
            "uses CLAUDE_CODE_OAUTH_TOKEN or the host login as one account."
        ),
    )
    claude_config_dirs: str | None = Field(
        default=None,
        description=(
            "Comma-separated Claude Code config dirs used as further accounts "
            "after the tokens — for running on a workstation where the "
            "accounts are logged in (~/.claude, ~/.claude-night, ~/.claude-3)."
        ),
    )
    claude_limit_cooldown_seconds: int = Field(
        default=3600,
        description=(
            "How long an account that hit its usage limit is skipped when the "
            "CLI error names no reset time."
        ),
    )
    claude_filter_model: str = Field(
        default="haiku",
        description=(
            "Claude CLI model for the relevance filter and the stage-1 "
            "classifier — the high-volume stages, so the cheapest tier."
        ),
    )
    report_narrator_model: str = Field(
        default="sonnet",
        description=(
            "Claude CLI model that writes the narrative over a self-report's "
            "metrics. Only the default: the stored settings row wins once the "
            "operator has saved one. One call per report (ADR-0015)."
        ),
    )
    chat_model: str = Field(
        default="sonnet",
        description=(
            "Model behind the operator chat: one reply per message, plus a "
            "short memory-extraction call after it. Outside the tick's budget."
        ),
    )
    consilium_veto_threshold: float = Field(
        default=0.9,
        description=(
            "Critic veto fires when its verdict is NONE with confidence >= "
            "this value — overrides a 2/3 majority into a no-trade (NONE). On a "
            "NONE vote that confidence means 'how disqualifying is my "
            "objection', so 0.9 admits only a concrete disqualifying fact. "
            "`hedge1-cli veto-stats` prices out other values against history."
        ),
    )
    daily_llm_budget_usd: float = Field(
        default=5.0,
        description="Maximum USD spend on LLM calls per calendar day.",
    )
    max_position_pct: Decimal = Field(
        default=Decimal("0.02"),
        description="Maximum fraction of account equity to risk per trade (e.g. 0.02 = 2%).",
    )
    analysis_openai_concurrency: int = Field(
        default=5,
        description=(
            "Max in-flight filter + classifier CLI calls during the parallel "
            "analysis wave. Each is a `claude -p` process; the cap bounds "
            "memory and keeps one account from tripping its rate limit."
        ),
    )
    # Engine pool sizing. SQLAlchemy defaults are 5 + 10 overflow which the
    # parallel analysis wave exhausts the moment a tick has more unanalyzed
    # news than the pool can hold (each per-news coroutine opens its own
    # session). Bumped to comfortably exceed
    # analysis_openai_concurrency + dashboard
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
    # Phase 0 news fetch+scrape: bound the per-tick scraping fan-out so the
    # parser does not open hundreds of sockets at once and so well-behaved
    # publishers don't see a thundering herd from one tick. The API
    # semaphore is mostly belt-and-suspenders — only 2 currents endpoints
    # exist today but the pattern stays consistent with wave-1/wave-2.
    news_scrape_concurrency: int = Field(
        default=10,
        description=(
            "Max in-flight article-body fetches during Phase 0 news"
            " ingestion. Each scrape takes ~10s timeout * N publishers,"
            " so this caps total Phase 0 wall time at roughly"
            " `ceil(N / news_scrape_concurrency) * 10s`."
        ),
    )
    news_api_concurrency: int = Field(
        default=1,
        description=(
            "Max in-flight Currents-API queries during Phase 0. The"
            " currents endpoints are rate-limited per key — keep this"
            " serialized by default to avoid burst 429s from comma-split"
            " keyword terms."
        ),
    )
    news_max_pages_per_term: int = Field(
        default=3,
        ge=1,
        description=(
            "Currents result pages read per search term. A further page is"
            " requested only when the previous one came back full, so a quiet"
            " term costs one request."
        ),
    )
    news_requests_per_tick: int = Field(
        default=40,
        ge=1,
        description=(
            "Ceiling on Currents requests in one tick, retries included. The"
            " Free tier allows 1000 a day; 40 x 24 hourly ticks stays under it."
            " Epic keywords and theme terms share the budget round-robin, so"
            " every source gets its first query before any gets a second page."
        ),
    )
    news_category_queries: str = Field(
        default="",
        description=(
            "Comma-separated Currents v2 categories fetched every tick in"
            " addition to the keyword searches, e.g."
            " 'economy_business_finance,science_technology'. Empty disables."
        ),
    )
    news_window_hard_cap: int = Field(
        default=600,
        ge=1,
        description=(
            "Most unanalysed news items one tick sends through the filter."
            " The newest are kept when the window holds more."
        ),
    )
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

    @model_validator(mode="after")
    def _bind_mode_to_broker_host(self) -> Settings:
        """The mode must name the account the base URL actually reaches.

        `capital_com_base_url` is what decides where orders land; the mode flag
        is only a guard if the two cannot disagree. A live host under
        `demo` mode would trade real money behind a demo label.
        """
        host = (urlsplit(self.capital_com_base_url.strip()).hostname or "").lower()
        targets_live = host == _CAPITAL_COM_LIVE_HOST
        if targets_live and self.capital_com_mode != "live":
            raise ValueError(
                f"CAPITAL_COM_BASE_URL points at the live host {_CAPITAL_COM_LIVE_HOST}; "
                "that requires CAPITAL_COM_MODE=live (and LIVE_TRADING_CONFIRMED=true)."
            )
        if self.capital_com_mode == "live" and not targets_live:
            raise ValueError(
                "CAPITAL_COM_MODE=live requires CAPITAL_COM_BASE_URL to be "
                f"https://{_CAPITAL_COM_LIVE_HOST}."
            )
        return self

    @model_validator(mode="after")
    def _require_basic_auth_for_live(self) -> Settings:
        """A live account is never served from an unauthenticated dashboard."""
        password = self.basic_auth_password
        auth_on = bool(self.basic_auth_user) and bool(
            password is not None and password.get_secret_value()
        )
        if self.capital_com_mode == "live" and not auth_on:
            raise ValueError(
                "CAPITAL_COM_MODE=live requires the HTTP Basic gate: set both "
                "BASIC_AUTH_USER and BASIC_AUTH_PASSWORD."
            )
        return self


def reveal(secret: SecretStr | None) -> str | None:
    """The value inside a `SecretStr`, or `None`.

    Every provider credential is a `SecretStr` so that a traceback, a `repr` of
    `Settings` or an accidental f-string prints `**********` instead of the key.
    Unwrapping is therefore explicit and greppable: one call site per place that
    genuinely puts the value on the wire.
    """
    return None if secret is None else secret.get_secret_value()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


# Module-level instance for convenient imports; `get_settings()` is the cached accessor.
settings = Settings()
