# [review:need-review] news-themes
# summary: re-exports the theme prompt types and adds `set_themes` to the
# service protocol so the tick can hand the stage-1 prompts its themes
"""Public API for the `analysis` module (ADR-0003).

Other modules import ONLY from here — never from analysis.models, analysis.repo,
analysis.services, or analysis.adapters directly.
"""

from __future__ import annotations

import shutil
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

import httpx

from src.analysis.adapters.openai import (
    _CLASSIFIER_MODEL,
    _FILTER_MODEL,
    _SYNTHESIZER_MODEL,
    OpenAIClient,
)
from src.analysis.adapters.verification import verify_openai_key, verify_openrouter_key
from src.analysis.consilium.schemas import ChatReply, Turn, Verdict
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import (
    LLMBudgetExceededError,
    LLMTimeoutError,
    LLMValidationError,
)
from src.analysis.instruments import (
    InstrumentLabels,
    InstrumentTerms,
    build_mention_terms,
    format_instrument_label,
)
from src.analysis.repo import (
    ChainClassification,
    ConsiliumTurnRow,
    ConsiliumVerdictRow,
    LLMCallWithNews,
    PeriodStats,
    RejectedSynthesisRow,
    RunAnalysisStats,
    SignalWithNews,
    SynthesisDetail,
    SynthesisSummary,
    analysis_stats_for_run,
    fetch_consilium_by_synthesis,
    get_synthesis_detail,
    insert_signal,
    list_analyzed_news_ids,
    list_calls_by_period,
    list_recent_signals_with_news,
    list_signals_by_epic,
    period_stats,
    signal_ids_by_epic,
    signal_ids_for_run,
    today_cost_usd,
)
from src.analysis.repo import (
    entry_price_estimates_by_signal_ids as _entry_price_estimates_by_signal_ids,
)
from src.analysis.repo import (
    list_classifications_for_run_and_asset as _list_classifications_for_run_and_asset,
)
from src.analysis.repo import (
    list_rejected_syntheses_for_asset_window as _list_rejected_syntheses_for_asset_window,
)
from src.analysis.repo import (
    list_syntheses_for_run as _list_syntheses_for_run,
)
from src.analysis.repo import (
    synthesis_ids_by_signal_ids as _synthesis_ids_by_signal_ids,
)
from src.analysis.schemas import (
    CLASSIFIER_ASSETS,
    Classification,
    ClassifiedNewsItem,
    Direction,
    FilterOutcome,
    Outcome,
    Period,
    SignalDTO,
    Synthesis,
    SynthInputs,
    TradeSignal,
)
from src.analysis.services import AnalysisServiceImpl
from src.analysis.themes import ThemePrompt, build_theme_prompts
from src.settings.credentials import resolved_settings
from src.settings.repo import ConsiliumConfig
from src.shared.clients.capital_com.repo import get_epic_by_name, get_tradeable_epics
from src.shared.config import reveal
from src.shared.db.session import get_sessionmaker

if TYPE_CHECKING:
    from decimal import Decimal

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from src.news.models import News
    from src.prices.schemas import Candle
    from src.shared.dto.quote import Quote


class OpenAIModels(Protocol):
    filter: str
    classifier: str
    synthesizer: str


class _OpenAIModelsDTO:
    filter = _FILTER_MODEL
    classifier = _CLASSIFIER_MODEL
    synthesizer = _SYNTHESIZER_MODEL


def get_openai_models() -> OpenAIModels:
    """Names of OpenAI models used per pipeline stage. Read-only for diagnostics."""
    return _OpenAIModelsDTO()


class AnalysisService(Protocol):
    def set_themes(self, themes: tuple[ThemePrompt, ...]) -> None: ...

    async def classify_and_persist(
        self,
        news: News,
        tick_id: int | None = None,
        *,
        cost_tracker: CostTracker | None = None,
    ) -> Outcome: ...

    async def run_filter_and_classify_wave(
        self,
        unanalyzed: list[News],
        tick_id: int,
        *,
        cost_tracker: CostTracker | None = None,
        on_start: Callable[[News], None] | None = None,
        on_complete: Callable[[News, Outcome], None] | None = None,
    ) -> dict[str, list[ClassifiedNewsItem]]: ...

    async def synthesize_for_asset(
        self,
        *,
        tick_id: int,
        asset: str,
        classified_items: list[ClassifiedNewsItem],
        quote: Quote,
        bars: list[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
        cost_tracker: CostTracker | None = None,
        on_turn: Callable[[Turn], None] | None = None,
        on_verdict: Callable[[Verdict], None] | None = None,
    ) -> Outcome: ...

    async def run_synth_wave(
        self,
        *,
        tick_id: int,
        classifications_by_asset: dict[str, list[ClassifiedNewsItem]],
        prepare_inputs: Callable[[str], Awaitable[SynthInputs | None]],
        cost_tracker: CostTracker | None = None,
        on_start: Callable[[str], None] | None = None,
        on_complete: (Callable[[str, Outcome, SynthInputs | None], None] | None) = None,
        on_turn: Callable[[str, Turn], None] | None = None,
        on_verdict: Callable[[str, Verdict], None] | None = None,
    ) -> dict[str, Outcome]: ...

    async def list_unprocessed_signals(
        self, session: AsyncSession, limit: int = 50
    ) -> list[SignalDTO]: ...

    async def mark_signal_processed(self, session: AsyncSession, signal_id: int) -> None: ...


@asynccontextmanager
async def analysis_service_cm(
    sessionmaker: async_sessionmaker[AsyncSession],
    http: httpx.AsyncClient,
    *,
    filter_threshold: float,
    daily_budget_usd: Decimal,
    openai_api_key: str | None,
    openrouter_api_key: str | None,
    consilium_provider: str,
    claude_cli_binary: str,
    consilium: ConsiliumConfig,
    veto_threshold: float,
    classifier_assets: tuple[str, ...],
    instrument_labels: InstrumentLabels | None = None,
    instrument_terms: InstrumentTerms | None = None,
    filter_provider: str = "openai",
    codex_cli_binary: str = "codex",
) -> AsyncGenerator[AnalysisService]:
    """Build the service against a sessionmaker.

    The service opens one AsyncSession per per-unit coroutine internally,
    so callers MUST pass a `async_sessionmaker[AsyncSession]` rather than
    a single session.

    Credentials fail fast at entry rather than letting a run degrade into a
    silent single-agent fallback. Which credential is required depends on
    `consilium_provider`: the OpenRouter transport needs an API key, the
    Claude CLI transport needs an authenticated binary on the host instead
    (`claude setup-token`, exported as CLAUDE_CODE_OAUTH_TOKEN).
    """
    if consilium_provider == "claude_cli":
        if shutil.which(claude_cli_binary) is None:
            raise RuntimeError(
                f"CONSILIUM_PROVIDER=claude_cli but {claude_cli_binary!r} is "
                "not on PATH. Install the Claude Code CLI in the image or set "
                "CLAUDE_CLI_BINARY to its full path."
            )
    elif openrouter_api_key is None:
        raise RuntimeError(
            "OPENROUTER_API_KEY is required for the consilium pipeline "
            "(consilium-03). Set the env var or wire a per-deployment secret."
        )
    if filter_provider == "codex_cli" and shutil.which(codex_cli_binary) is None:
        raise RuntimeError(
            f"FILTER_PROVIDER=codex_cli but {codex_cli_binary!r} is not on "
            "PATH. Install the Codex CLI (logged in with `codex login`) or "
            "set CODEX_CLI_BINARY to its full path."
        )
    yield AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        http=http,
        filter_threshold=filter_threshold,
        daily_budget_usd=daily_budget_usd,
        openai_api_key=openai_api_key,
        openrouter_api_key=openrouter_api_key,
        consilium_provider=consilium_provider,
        claude_cli_binary=claude_cli_binary,
        consilium=consilium,
        veto_threshold=veto_threshold,
        classifier_assets=classifier_assets,
        instrument_labels=instrument_labels,
        instrument_terms=instrument_terms,
        filter_provider=filter_provider,
        codex_cli_binary=codex_cli_binary,
    )


async def get_classifier_assets(session: AsyncSession) -> tuple[str, ...]:
    """Live tradeable-epics whitelist (`capital_com_epics.tradeable=true`).

    The orchestrator calls this once per tick and threads the result into
    `analysis_service_cm`. The classifier prompt + JSON schema are built from
    this set, so toggling `tradeable` flags on the dashboard takes effect on
    the next tick with no code change.
    """
    rows = await get_tradeable_epics(session)
    return tuple(row.epic for row in rows)


async def get_instrument_labels(session: AsyncSession) -> dict[str, str]:
    """Prompt labels for the live tradeable set: epic -> "EPIC (Name, CLASS)".

    Read alongside `get_classifier_assets` once per tick. Rows whose broker
    metadata has not been refreshed yet map to the bare epic, so the prompt
    degrades to the previous behaviour instead of breaking.
    """
    rows = await get_tradeable_epics(session)
    return {
        row.epic: format_instrument_label(row.epic, row.name, row.asset_class)
        for row in rows
    }


async def get_instrument_terms(session: AsyncSession) -> dict[str, tuple[str, ...]]:
    """Mention-check dictionary for the live tradeable set: epic -> terms.

    Read alongside `get_instrument_labels` once per tick. Built from the
    broker's `name` column, never from `keyword`: the keyword is what we
    *search* news with (the BTTUSD row may carry "bitcoin"), so matching on
    it would confirm the very mislabelling the check looks for.
    """
    rows = await get_tradeable_epics(session)
    return {row.epic: build_mention_terms(row.epic, row.name) for row in rows}


async def suggest_keywords_for_epic(epic: str) -> str:
    """Cross-module entry point for admin "suggest keywords" UI action.

    Routes the call through `analysis/` (ADR-0013/0015 — only this module
    talks to OpenAI). Spins up its own httpx client; not part of the trading
    hot path. Raises on misconfiguration or API failure.
    """
    settings = await resolved_settings()
    api_key = reveal(settings.openai_api_key)
    if not api_key:
        raise RuntimeError("OpenAI API key is not configured")
    async with get_sessionmaker()() as session:
        row = await get_epic_by_name(session, epic)
    label = (
        format_instrument_label(row.epic, row.name, row.asset_class)
        if row is not None
        else None
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, api_key)
        return await client.suggest_keywords_for_epic(epic, label=label)


async def complete_text(
    messages: list[dict[str, str]], *, model: str
) -> ChatReply | None:
    """One free-form completion on `model`, for a caller outside the trading path.

    Cross-module entry point (ADR-0003/0013): a service that wants prose out of
    an LLM asks here rather than holding a client of its own, which is what
    keeps every provider credential and every tariff inside `analysis/`.

    Deliberately not billed and not persisted. No `CostTracker`: the callers
    are one call per artefact rather than a wave, so the tick's daily cap has
    nothing to protect against. No `llm_calls` row either — that table is the
    pipeline's ledger, and a self-report's own spend appearing there would
    show up as pipeline cost in the next report's money metrics.

    Returns None when the provider fails; raises only on misconfiguration.
    """
    settings = await resolved_settings()
    api_key = reveal(settings.openai_api_key)
    if not api_key:
        raise RuntimeError("OpenAI API key is not configured")
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, api_key)
        return await client.complete_text(messages, model=model)


async def save_signal(
    session: AsyncSession,
    news_id: int,
    signal: TradeSignal,
) -> None:
    """Persist a TradeSignal to the signals table and commit."""
    await insert_signal(session, news_id=news_id, signal=signal)
    await session.commit()


async def list_recent_analysis(session: AsyncSession, limit: int = 50) -> list[SignalWithNews]:
    """Return signals joined with news title/url, newest first."""
    return await list_recent_signals_with_news(session, limit)


async def get_synthesis_by_id(session: AsyncSession, synthesis_id: int) -> SynthesisDetail | None:
    """Read-only accessor for the chart decision endpoint.

    Returns the `asset_synthesis` row joined with its linked `signals` row,
    or None when no synthesis with that id exists. Keeps both tables behind
    `analysis.api` per ADR-0003.
    """
    return await get_synthesis_detail(session, synthesis_id)


async def list_syntheses_for_run(session: AsyncSession, run_id: int) -> list[SynthesisSummary]:
    """All `asset_synthesis` rows for one orchestrator run, oldest first.

    Used by the dashboard run-detail view to render a 📈 chart-link per
    synthesis without exposing the table to other modules (ADR-0003).
    """
    return await _list_syntheses_for_run(session, run_id)


async def synthesis_ids_by_signal_ids(
    session: AsyncSession, signal_ids: list[int]
) -> dict[int, int]:
    """Map `{signal_id: synthesis_id}` — used by the chart-markers endpoint
    to attach each executed trade's originating synthesis without exposing
    the `asset_synthesis` table to other modules (ADR-0003)."""
    return await _synthesis_ids_by_signal_ids(session, signal_ids)


async def list_rejected_syntheses_for_asset_window(
    session: AsyncSession,
    asset: str,
    from_dt: datetime,
    to_dt: datetime,
) -> list[RejectedSynthesisRow]:
    """Syntheses for `asset` in `[from_dt, to_dt]` that produced no signal.

    Used by the chart markers endpoint to overlay NONE decisions alongside
    executed trades. Keeps the `asset_synthesis` table behind `analysis.api`
    (ADR-0003).
    """
    return await _list_rejected_syntheses_for_asset_window(session, asset, from_dt, to_dt)


async def list_classifications_for_run_and_asset(
    session: AsyncSession, run_id: int, asset: str
) -> list[ChainClassification]:
    """Classifications the synthesizer saw for `(run_id, asset)`.

    Powers the chart decision-chain side panel — news + classifications +
    synthesis stacked top-to-bottom in chronological order.
    """
    return await _list_classifications_for_run_and_asset(session, run_id, asset)


async def entry_price_estimates_by_signal_ids(
    session: AsyncSession, signal_ids: list[int]
) -> dict[int, Decimal | None]:
    """Map `{signal_id: signals.entry_price_estimate}` — used by the chart
    markers endpoint to compute slippage between the LLM-emitted estimate
    and the actual fill price. NULL for pre-migration-0009 signals."""
    return await _entry_price_estimates_by_signal_ids(session, signal_ids)


async def filter_unanalyzed_news_ids(session: AsyncSession, news_ids: list[int]) -> set[int]:
    """Subset of `news_ids` with no LLM call yet — the news Phase 2 must process.

    Cross-module composition entry point (ADR-0003): the orchestrator owns the
    `news` ↔ `analysis` join in Python rather than crossing table boundaries —
    `news` lists candidates, `analysis` (which owns `llm_calls`) filters them.

    "Analyzed" is keyed on the stage-0 filter row (`llm_calls`): an irrelevant
    news still counts as analyzed and is not re-classified on the next tick.
    """
    analyzed = await list_analyzed_news_ids(session, news_ids)
    return set(news_ids) - analyzed


__all__ = [
    "CLASSIFIER_ASSETS",
    "AnalysisService",
    "ChainClassification",
    "ChatReply",
    "Classification",
    "ClassifiedNewsItem",
    "ConsiliumTurnRow",
    "ConsiliumVerdictRow",
    "CostTracker",
    "Direction",
    "FilterOutcome",
    "LLMBudgetExceededError",
    "LLMCallWithNews",
    "LLMTimeoutError",
    "LLMValidationError",
    "Outcome",
    "Period",
    "PeriodStats",
    "RejectedSynthesisRow",
    "RunAnalysisStats",
    "SignalDTO",
    "SignalWithNews",
    "SynthInputs",
    "Synthesis",
    "SynthesisDetail",
    "SynthesisSummary",
    "ThemePrompt",
    "TradeSignal",
    "Turn",
    "Verdict",
    "analysis_service_cm",
    "analysis_stats_for_run",
    "build_theme_prompts",
    "complete_text",
    "entry_price_estimates_by_signal_ids",
    "fetch_consilium_by_synthesis",
    "filter_unanalyzed_news_ids",
    "get_classifier_assets",
    "get_instrument_labels",
    "get_instrument_terms",
    "get_openai_models",
    "get_synthesis_by_id",
    "list_analyzed_news_ids",
    "list_calls_by_period",
    "list_classifications_for_run_and_asset",
    "list_recent_analysis",
    "list_rejected_syntheses_for_asset_window",
    "list_signals_by_epic",
    "list_syntheses_for_run",
    "period_stats",
    "save_signal",
    "signal_ids_by_epic",
    "signal_ids_for_run",
    "suggest_keywords_for_epic",
    "synthesis_ids_by_signal_ids",
    "today_cost_usd",
    "verify_openai_key",
    "verify_openrouter_key",
]
