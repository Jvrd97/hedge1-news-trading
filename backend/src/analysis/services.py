# [review:need-review] news-themes
# summary: the filter and classifier calls carry the tick's thematic shocks,
# set once per tick through `set_themes`
"""AnalysisServiceImpl — Qwen relevance filter -> stage-1 classifier ->
stage-2 synthesizer (ADR-0024).

Two-stage flow:
  1. `classify_and_persist` runs per news item: Qwen filter (with gpt-4o-mini
     fallback per ADR-0013) -> gpt-4o-mini classifier. Persists
     `news_classifications` ONLY — signals come from stage 2.
  2. `synthesize_for_asset` runs per (tick, asset): receives the per-asset
     pack of classified news + live quote + recent OHLC + indicators, calls
     gpt-5.5 once, persists `asset_synthesis` and (on BUY/SELL) a `signals`
     row with absolute prices (ADR-0023).

Concurrency shape (slice 1 of analysis-async-parallelization):
  - Constructor takes `async_sessionmaker`, never an `AsyncSession`. Each
    per-unit coroutine opens its OWN session via the sessionmaker.
  - Results travel in band as `Outcome` values; the legacy
    `last_filter_outcome` instance side-channel is gone.
  - Error matrix is explicit per coroutine (see _persist_classification /
    _persist_synthesis): IntegrityError -> idempotent ok, OperationalError ->
    one retry in a fresh session, other SQLAlchemyError -> raise (fail tick),
    LLM-tier exceptions -> Outcome.fail (no raise).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from decimal import Decimal
from urllib.parse import urlsplit

import httpx
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.analysis import repo
from src.analysis.adapters.claude_cli import ClaudeCLIClient
from src.analysis.adapters.codex_cli import MODEL_LABEL as CODEX_MODEL_LABEL
from src.analysis.adapters.codex_cli import CodexCLIClient
from src.analysis.adapters.openai import OpenAIClient
from src.analysis.adapters.openrouter import OpenRouterClient
from src.analysis.concurrency import db_semaphore
from src.analysis.consilium import (
    ANALYST_AGENT,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
    OPTIMIST_AGENT,
    ConsiliumResult,
    Moderator,
    Turn,
    Verdict,
)
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMTimeoutError, LLMValidationError
from src.analysis.instruments import (
    InstrumentLabels,
    InstrumentTerms,
    asset_is_mentioned,
)
from src.analysis.schemas import (
    Classification,
    ClassifiedNewsItem,
    FilterOutcome,
    Outcome,
    PackItem,
    SignalDTO,
    SynthInputs,
)
from src.analysis.themes import ThemePrompt
from src.news.models import News
from src.prices.schemas import Candle
from src.settings.repo import ConsiliumConfig, SeatConfig
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

# Module-level so it shows up in structured logs (ADR-0016).
_CRITICAL_ALERT = "critical_alert"

# `settings.consilium_provider` value that swaps the three seats onto the
# Claude Code CLI. Any other value keeps the OpenRouter transport.
_PROVIDER_CLAUDE_CLI = "claude_cli"

# Per-article body cap in the consilium prompt. The scraped `full_text` gives
# agents real substance over the Currents `snippet`, but the pack is resent on
# every turn, so an uncapped body multiplies token spend against the daily LLM
# cap (ADR-0015). The lede carries the gist; 2000 chars ≈ 500 tokens/article.
_FULLTEXT_PROMPT_CAP = 2000

# Printed instead of a publisher domain when the article URL is missing or
# unparseable — an empty field reads to a seat like a redacted source.
_UNKNOWN_SOURCE = "(unknown source)"


def _opt_decimal(value: float | None) -> Decimal | None:
    """Float score to a Numeric column value, keeping "absent" absent.

    `Decimal(str(None))` would raise; a 0.0 stand-in would be indistinguishable
    from a score the model actually returned.
    """
    return None if value is None else Decimal(str(value))


def _dedupe_by_title(items: list[ClassifiedNewsItem]) -> list[ClassifiedNewsItem]:
    """Collapse syndicated copies of one article.

    Currents serves the same piece under several URLs (utm-tagged, syndicated
    to another host), and the url_hash key treats each as a distinct story: run
    #11 fed the consilium three identical `[BUY 0.80]` blocks for one article
    and let them count as three independent confirmations. Keeps the first
    occurrence, so the caller's ordering decides which copy survives.
    """
    seen: set[str] = set()
    unique: list[ClassifiedNewsItem] = []
    for item in items:
        key = " ".join(item.title.casefold().split())
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique


def _source_domain(url: str) -> str:
    """Publisher host for one article URL.

    `News.source` cannot be used here: Currents puts the byline in it ("Kyle
    Torpey"), so the pack could not tell a wire service from a blog reprint.
    The host is the closest thing to a publisher identity we actually store.
    """
    try:
        netloc = urlsplit(url).netloc
    except ValueError:
        # urlsplit rejects e.g. bracketed-IPv6 garbage; a malformed URL is a
        # missing source, not a tick failure.
        return _UNKNOWN_SOURCE
    host = netloc.casefold().removeprefix("www.")
    return host or _UNKNOWN_SOURCE


def _pack_items(items: list[ClassifiedNewsItem]) -> list[PackItem]:
    """Project classified items into what the seats and the adapters render."""
    return [
        PackItem(
            title=item.title,
            body=_consilium_body(item),
            direction=item.direction,
            confidence=item.confidence,
            source=_source_domain(item.url),
            published_at=item.published_at,
        )
        for item in items
    ]


def _consilium_body(item: ClassifiedNewsItem) -> str:
    """Pick the article text shown to the consilium, labelled by completeness.

    A blocked scrape (publisher 403/404 — Bloomberg, investing.com and Reddit
    all refuse us) leaves only the two-line Currents teaser, which read exactly
    like a full article in the pack and carried the same weight. The marker
    lets a seat discount what it cannot actually read.
    """
    if item.full_text:
        return item.full_text[:_FULLTEXT_PROMPT_CAP]
    if item.snippet:
        return f"[TEASER ONLY - article body unavailable] {item.snippet}"
    return "[HEADLINE ONLY - no body or teaser available]"


class AnalysisServiceImpl:
    # Thematic shocks for the stage-1 prompts, already intersected with the
    # tradeable set. Set per tick via `set_themes`; empty means "no themes",
    # which renders the prompts exactly as before themes existed.
    _themes: tuple[ThemePrompt, ...] = ()

    def __init__(
        self,
        *,
        sessionmaker: async_sessionmaker[AsyncSession],
        http: httpx.AsyncClient,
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
    ) -> None:
        # Holds no session as instance state — each coroutine opens its own.
        self._sessionmaker = sessionmaker
        # Stages 1-2 (filter + classify): gpt-4o-mini via the OpenAI API, or
        # `codex exec` on a ChatGPT subscription when filter_provider='codex_cli'.
        self._openai: OpenAIClient | CodexCLIClient
        if filter_provider == "codex_cli":
            self._openai = CodexCLIClient(binary=codex_cli_binary)
            self._filter_model = CODEX_MODEL_LABEL
        else:
            self._openai = OpenAIClient(http, openai_api_key)
            self._filter_model = "gpt-4o-mini"
        # Stage 3 consilium: three seats (coordinator/analyst/critic), each an
        # OpenRouter client. v1 points all three at DeepSeek (cheap; roles do
        # the differentiating) but the per-seat model is configurable. The
        # mandatory-key check happens at `analysis_service_cm` entry so a
        # misconfigured run fails fast rather than at the first synthesis.
        # Seats are built per synthesis, not held here: a ClaudeCLIClient
        # owns a CLI session, and reusing one across assets would carry the
        # gold discussion into the oil one.
        self._provider = consilium_provider
        self._claude_cli_binary = claude_cli_binary
        self._openrouter_api_key = openrouter_api_key
        self._http = http
        self._consilium = consilium
        self._veto_threshold = veto_threshold
        self._threshold = filter_threshold
        # `daily_budget_usd` is retained for the CostTracker hook in slice 4.
        self._budget = daily_budget_usd
        # Live tradeable-epics snapshot taken by the orchestrator at tick start.
        self._classifier_assets = classifier_assets
        # epic -> "EPIC (Name, ASSET_CLASS)" for prompt text only; every
        # identifier downstream stays the bare epic.
        self._instrument_labels = instrument_labels
        # epic -> terms that count as naming it in an article. Observability
        # only: a classification whose asset is never mentioned still gets
        # persisted (see `_check_asset_mention`).
        self._instrument_terms = instrument_terms

    def set_themes(self, themes: tuple[ThemePrompt, ...]) -> None:
        """Thematic shocks the filter and classifier prompts should know about."""
        self._themes = themes

    # ── public coroutines ──────────────────────────────────────────────────

    async def classify_and_persist(
        self,
        news: News,
        tick_id: int | None = None,
        *,
        cost_tracker: CostTracker | None = None,
    ) -> Outcome:
        """Filter -> stage-1 classifier for one news item.

        Owns its own AsyncSession for the duration of the coroutine. Returns
        an `Outcome` carrying the classification (when persisted) plus the
        filter telemetry (when the filter actually ran). Never raises on LLM
        failures — those produce `Outcome.fail(...)`; DB failures past the
        retry budget DO raise (fail the tick).
        """
        # `tick_id` is also stamped onto the filter `llm_calls.run_id` below
        # so the runs-detail dashboard can attribute LLM cost per orchestrator
        # run. Direct callers in tests may omit it (run_id stays NULL).
        news_id: int = sa_inspect(news).identity[0]  # type: ignore[index]
        title: str = news.title
        snippet: str = news.snippet
        text: str = news.full_text or ""

        async with db_semaphore(), self._sessionmaker() as session:
            if await repo.has_classification(session, news_id):
                # Idempotent skip — filter telemetry is unknown here.
                return Outcome.ok()

            try:
                filter_outcome, passed = await self._run_filter(
                    session, news_id, title, snippet, text,
                    tick_id=tick_id,
                    cost_tracker=cost_tracker,
                )
            except (LLMTimeoutError, LLMValidationError, httpx.HTTPStatusError) as exc:
                self._alert("filter_llm_failure", news_id=news_id, exc=exc)
                return Outcome.fail(f"filter_{type(exc).__name__}")
            except OperationalError as exc:
                # Filter-row commit hit a transient DB error. Per matrix:
                # log + raise (no retry inside filter — it has already
                # partially run; let the orchestrator handle as fail-tick).
                await session.rollback()
                self._alert("filter_db_operational", news_id=news_id, exc=exc)
                raise
            except SQLAlchemyError as exc:
                await session.rollback()
                self._alert("filter_db_failure", news_id=news_id, exc=exc)
                raise

            if not passed:
                return Outcome.ok(filter=filter_outcome)

            try:
                result = await self._openai.classify_news(
                    title,
                    snippet,
                    assets=self._classifier_assets,
                    labels=self._instrument_labels,
                    cost_tracker=cost_tracker,
                    themes=self._themes,
                )
            except (LLMTimeoutError, LLMValidationError, httpx.HTTPStatusError) as exc:
                self._alert("classifier_llm_failure", news_id=news_id, exc=exc)
                return Outcome.fail(
                    f"classifier_{type(exc).__name__}", filter=filter_outcome
                )

            if result is None:
                logger.warning("classify_news returned None news_id=%d", news_id)
                return Outcome.fail("classifier_unavailable", filter=filter_outcome)

            if result.asset is not None:
                self._check_asset_mention(
                    news_id=news_id,
                    asset=result.asset,
                    text=f"{title}\n{snippet}\n{text}",
                )

        # Open a fresh session for the persistence step so a retry has a
        # clean transactional baseline.
        return await self._persist_classification(
            news_id=news_id,
            result=result,
            filter_outcome=filter_outcome,
            attempt=1,
            tick_id=tick_id,
        )

    async def run_filter_and_classify_wave(
        self,
        unanalyzed: list[News],
        tick_id: int,
        *,
        cost_tracker: CostTracker | None = None,
        on_start: Callable[[News], None] | None = None,
        on_complete: Callable[[News, Outcome], None] | None = None,
    ) -> dict[str, list[ClassifiedNewsItem]]:
        """Parallel wave-1: fan out filter+classify over every unanalyzed news.

        Single `asyncio.gather` bounded by provider semaphores (held inside
        the adapters — see `analysis.concurrency`). LLM-tier failures surface
        as `Outcome.fail(...)` per the slice-1 error matrix and do NOT raise,
        so `return_exceptions=False` is intentional — any exception that
        bubbles up here (e.g. exhausted-retry DB errors) is a real fail-tick
        signal the caller wants to see.

        `on_start` / `on_complete` are optional observer hooks the orchestrator
        wires into the progress counters; the service itself stays
        oblivious to UI state (ADR-0003 module boundary).

        Returns the same `{asset: [ClassifiedNewsItem, ...]}` shape the old
        sequential `_run_phase2` produced, so stage-2 synth is unchanged.
        """
        if not unanalyzed:
            return {}

        async def _one(news: News) -> tuple[News, Outcome]:
            if on_start is not None:
                on_start(news)
            outcome = await self.classify_and_persist(
                news, tick_id, cost_tracker=cost_tracker
            )
            if on_complete is not None:
                on_complete(news, outcome)
            return news, outcome

        results = await asyncio.gather(*[_one(n) for n in unanalyzed])

        by_asset: dict[str, list[ClassifiedNewsItem]] = {}
        for news, outcome in results:
            c = outcome.classification
            if (
                c is not None
                and c.asset is not None
                and c.direction is not None
                and c.confidence is not None
            ):
                by_asset.setdefault(c.asset, []).append(
                    ClassifiedNewsItem(
                        news_id=news.id,
                        title=news.title,
                        snippet=news.snippet,
                        direction=c.direction,
                        confidence=c.confidence,
                        published_at=news.published_at,
                        full_text=news.full_text,
                        url=news.url,
                        source=news.source,
                    )
                )
        return by_asset

    def _seat(self, seat: SeatConfig) -> OpenRouterClient | ClaudeCLIClient:
        """Build one consilium seat on the configured transport.

        Called per synthesis: a CLI seat carries a session, so one instance
        must not outlive the discussion it belongs to.
        """
        if self._provider == _PROVIDER_CLAUDE_CLI:
            return ClaudeCLIClient(
                model=seat.model,
                effort=seat.effort,
                binary=self._claude_cli_binary,
            )
        # OpenRouter has no effort knob — the seat's model carries the choice.
        return OpenRouterClient(self._http, self._openrouter_api_key, model=seat.model)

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
    ) -> Outcome:
        """Stage-2: call gpt-5.5 once per asset and persist asset_synthesis
        (plus a signals row on BUY/SELL).

        Owns its own AsyncSession. Returns an `Outcome` with `synthesis`
        populated on success or `error` set on failure. Idempotent re-runs
        (UNIQUE(tick_id, asset)) are treated as success.
        """
        if not classified_items:
            return Outcome.ok()

        # Deterministic order in -> deterministic prompt out (slice 3 of
        # analysis-async-parallelization). Sort by published_at ASC with
        # news_id ASC as tiebreak; any caller-side shuffle becomes a no-op.
        ordered_items = _dedupe_by_title(
            sorted(classified_items, key=lambda i: (i.published_at, i.news_id))
        )
        news_items = _pack_items(ordered_items)
        moderator = Moderator(
            coordinator=(
                COORDINATOR_AGENT,
                "coordinator",
                self._seat(self._consilium.coordinator),
            ),
            analysts=[
                (ANALYST_AGENT, "analyst", self._seat(self._consilium.analyst)),
                (OPTIMIST_AGENT, "optimist", self._seat(self._consilium.optimist)),
                (CRITIC_AGENT, "critic", self._seat(self._consilium.critic)),
            ],
            critic_agent=CRITIC_AGENT,
            veto_threshold=self._veto_threshold,
        )
        try:
            consilium = await moderator.run(
                asset=asset,
                asset_label=(
                    self._instrument_labels.get(asset)
                    if self._instrument_labels
                    else None
                ),
                news_items=news_items,
                quote=quote,
                bars=bars,
                rsi=rsi,
                sma=sma,
                cost_tracker=cost_tracker,
                on_turn=on_turn,
                on_verdict=on_verdict,
            )
        except (LLMTimeoutError, LLMValidationError, httpx.HTTPStatusError) as exc:
            self._alert("synth_llm_failure", asset=asset, tick_id=tick_id, exc=exc)
            return Outcome.fail(f"synth_{type(exc).__name__}")

        if consilium is None:
            logger.warning(
                "synthesize down for asset=%s tick_id=%d -- fail-closed",
                asset,
                tick_id,
            )
            return Outcome.fail("synth_unavailable")

        # Pick the representative news_id for the signal row: highest
        # classifier confidence wins; ties broken by news_id order from the
        # input list.
        primary = max(
            ordered_items,
            key=lambda item: (item.confidence, -item.news_id),
        )

        return await self._persist_synthesis(
            consilium=consilium,
            primary_news_id=primary.news_id,
            tick_id=tick_id,
            asset=asset,
            attempt=1,
        )

    async def run_synth_wave(
        self,
        *,
        tick_id: int,
        classifications_by_asset: dict[str, list[ClassifiedNewsItem]],
        prepare_inputs: Callable[[str], Awaitable[SynthInputs | None]],
        cost_tracker: CostTracker | None = None,
        on_start: Callable[[str], None] | None = None,
        on_complete: (
            Callable[[str, Outcome, SynthInputs | None], None] | None
        ) = None,
        on_turn: Callable[[str, Turn], None] | None = None,
        on_verdict: Callable[[str, Verdict], None] | None = None,
    ) -> dict[str, Outcome]:
        """Stage-2 parallel wave: one synth coroutine per asset, gathered.

        Each coroutine runs `quote -> bars -> synth -> persist` sequentially
        internally (the `prepare_inputs(asset)` callable returned by the
        orchestrator owns the broker+SQL reads so the quote stays fresh
        against its synth). Coroutines start only after this method is
        awaited — the caller is responsible for awaiting wave 1 first.

        `prepare_inputs(asset)` may return `None` to signal "skip this asset"
        (e.g. broker quote fetch failed); the outcome then surfaces as
        `Outcome.fail("synth_inputs_unavailable")` so the per-asset failure
        does not poison the rest of the wave.

        Observer hooks (slice 3): `on_start(asset)` fires as the per-asset
        coroutine enters the wave, `on_complete(asset, outcome, inputs)`
        fires once it has fully resolved. The service stays oblivious to UI
        state (ADR-0003) — the orchestrator wires these into
        `progress.wave2_*`.
        """
        items_iter = [
            (asset, items)
            for asset, items in classifications_by_asset.items()
            if items
        ]
        if not items_iter:
            return {}

        async def _one(asset: str, items: list[ClassifiedNewsItem]) -> tuple[
            str, Outcome, SynthInputs | None
        ]:
            if on_start is not None:
                on_start(asset)
            inputs: SynthInputs | None
            try:
                inputs = await prepare_inputs(asset)
            except Exception as exc:  # caller-supplied callable; isolate
                self._alert("synth_prepare_inputs_failed", asset=asset, exc=exc)
                inputs = None

            if inputs is None:
                outcome = Outcome.fail("synth_inputs_unavailable")
            else:
                # Bind the asset into the per-turn/-verdict observers so the
                # asset-oblivious moderator callback stays (asset, payload).
                def asset_on_turn(turn: Turn, _a: str = asset) -> None:
                    if on_turn is not None:
                        on_turn(_a, turn)

                def asset_on_verdict(verdict: Verdict, _a: str = asset) -> None:
                    if on_verdict is not None:
                        on_verdict(_a, verdict)

                outcome = await self.synthesize_for_asset(
                    tick_id=tick_id,
                    asset=asset,
                    classified_items=items,
                    quote=inputs.quote,
                    bars=inputs.bars,
                    rsi=inputs.rsi,
                    sma=inputs.sma,
                    cost_tracker=cost_tracker,
                    on_turn=asset_on_turn,
                    on_verdict=asset_on_verdict,
                )
            if on_complete is not None:
                on_complete(asset, outcome, inputs)
            return asset, outcome, inputs

        results = await asyncio.gather(
            *[_one(asset, items) for asset, items in items_iter]
        )
        return {asset: outcome for asset, outcome, _ in results}

    async def list_unprocessed_signals(
        self, session: AsyncSession, limit: int = 50
    ) -> list[SignalDTO]:
        """Signals not yet consumed by Phase 3, oldest first."""
        return await repo.list_unprocessed_signals(session, limit)

    async def mark_signal_processed(
        self, session: AsyncSession, signal_id: int
    ) -> None:
        """Stamp a signal as processed and commit, so it is not re-evaluated."""
        await repo.mark_signal_processed(session, signal_id)
        await session.commit()

    # ── persistence helpers (own their session + error matrix) ────────────

    async def _persist_classification(
        self,
        *,
        news_id: int,
        result: Classification,
        filter_outcome: FilterOutcome | None,
        attempt: int,
        tick_id: int | None = None,
    ) -> Outcome:
        async with db_semaphore(), self._sessionmaker() as session:
            try:
                await repo.insert_classification(
                    session,
                    news_id=news_id,
                    asset=result.asset,
                    direction=result.direction,
                    confidence=result.confidence,
                    model=result.model,
                    raw_response=result.raw_response,
                    latency_ms=result.latency_ms,
                    cost_usd=result.cost_usd,
                    prompt_text=result.prompt_text,
                )
                # The classifier's spend lived only in `news_classifications`,
                # so `today_cost_usd` — which reads `llm_calls` — seeded the
                # daily cap short by every classification of the day.
                await repo.record_llm_call(
                    session,
                    news_id=news_id,
                    model=result.model,
                    decision="classifier",
                    cost_usd=result.cost_usd,
                    raw_response=result.raw_response,
                    run_id=tick_id,
                )
                await session.commit()
            except IntegrityError:
                await session.rollback()
                existing = await repo.get_classification_by_news_id(session, news_id)
                logger.info(
                    "classification idempotency race news_id=%d", news_id
                )
                return Outcome.ok(
                    classification=existing or result, filter=filter_outcome
                )
            except OperationalError as exc:
                await session.rollback()
                if attempt >= 2:
                    self._alert(
                        "classification_db_operational_giveup",
                        news_id=news_id,
                        exc=exc,
                    )
                    raise
                logger.warning(
                    "classification operational error news_id=%d -- retry once",
                    news_id,
                )
                return await self._persist_classification(
                    news_id=news_id,
                    result=result,
                    filter_outcome=filter_outcome,
                    attempt=attempt + 1,
                    tick_id=tick_id,
                )
            except SQLAlchemyError as exc:
                await session.rollback()
                self._alert(
                    "classification_db_failure", news_id=news_id, exc=exc
                )
                raise

        logger.info(
            "classify_news: news_id=%d asset=%s direction=%s confidence=%s",
            news_id,
            result.asset,
            result.direction,
            result.confidence,
        )
        return Outcome.ok(classification=result, filter=filter_outcome)

    async def _persist_synthesis(
        self,
        *,
        consilium: ConsiliumResult,
        primary_news_id: int,
        tick_id: int,
        asset: str,
        attempt: int,
    ) -> Outcome:
        synthesis = consilium.synthesis
        async with db_semaphore(), self._sessionmaker() as session:
            try:
                synthesis_id, signal_id = await repo.persist_synthesis(
                    session,
                    tick_id=tick_id,
                    synthesis=synthesis,
                    primary_news_id=primary_news_id,
                    degraded=consilium.degraded,
                    degraded_reason=consilium.degraded_reason,
                )
                # Double-write: every consilium turn becomes one
                # consilium_turns row + one llm_calls row linked to this
                # synthesis. Same TX so a failure on either side rolls back
                # both — no half-written transcripts.
                for turn in consilium.turns:
                    await repo.write_consilium_turn(
                        session,
                        synthesis_id=synthesis_id,
                        turn_idx=turn.turn_idx,
                        agent=turn.agent,
                        role=turn.role,
                        content=turn.content,
                        model=turn.model,
                        tokens_in=turn.tokens_in,
                        tokens_out=turn.tokens_out,
                        cost_usd=turn.cost_usd,
                        raw_response=turn.raw_response,
                    )
                    await repo.record_llm_call(
                        session,
                        news_id=primary_news_id,
                        model=turn.model,
                        decision="consilium_turn",
                        prompt_tokens=turn.tokens_in,
                        completion_tokens=turn.tokens_out,
                        cost_usd=turn.cost_usd,
                        raw_response=turn.raw_response,
                        run_id=tick_id,
                        synthesis_id=synthesis_id,
                        prompt_text=turn.prompt_text,
                    )
                for verdict in consilium.verdicts:
                    await repo.write_consilium_verdict(
                        session,
                        synthesis_id=synthesis_id,
                        agent=verdict.agent,
                        direction=verdict.direction,
                        confidence=verdict.confidence,
                        rationale=verdict.rationale,
                        has_veto=verdict.has_veto,
                    )
                await session.commit()
            except IntegrityError:
                await session.rollback()
                logger.info(
                    "asset already synthesized concurrently tick_id=%d asset=%s",
                    tick_id,
                    asset,
                )
                return Outcome.ok(synthesis=synthesis)
            except OperationalError as exc:
                await session.rollback()
                if attempt >= 2:
                    self._alert(
                        "synth_db_operational_giveup",
                        asset=asset,
                        tick_id=tick_id,
                        exc=exc,
                    )
                    raise
                logger.warning(
                    "synth operational error asset=%s tick_id=%d -- retry once",
                    asset,
                    tick_id,
                )
                return await self._persist_synthesis(
                    consilium=consilium,
                    primary_news_id=primary_news_id,
                    tick_id=tick_id,
                    asset=asset,
                    attempt=attempt + 1,
                )
            except SQLAlchemyError as exc:
                await session.rollback()
                self._alert(
                    "synth_db_failure", asset=asset, tick_id=tick_id, exc=exc
                )
                raise

        # Everything needed to answer "why did this tick produce no signal"
        # without opening a SQL client: the tag the aggregator chose, how long
        # the seats talked, who actually voted, and whether the critic vetoed.
        raw = synthesis.raw_response or {}
        logger.info(
            "synthesize: tick=%d asset=%s direction=%s confidence=%s "
            "reason=%s turns=%d voted=%s veto=%s degraded=%s",
            tick_id,
            asset,
            synthesis.direction,
            synthesis.confidence,
            raw.get("decision"),
            len(consilium.turns),
            ",".join(v.agent for v in consilium.verdicts) or "none",
            any(v.has_veto for v in consilium.verdicts),
            consilium.degraded_reason or "no",
        )
        return Outcome.ok(synthesis=replace(synthesis, signal_id=signal_id))

    # ── filter (openai-only — Qwen tier removed) ──────────────────────────

    async def _run_filter(
        self,
        session: AsyncSession,
        news_id: int,
        title: str,
        snippet: str,
        text: str,
        *,
        tick_id: int | None = None,
        cost_tracker: CostTracker | None = None,
    ) -> tuple[FilterOutcome, bool]:
        """gpt-4o-mini relevance filter. Returns (filter_outcome, passed).
        Commits the llm_calls row on `session`. Fail-closed (returns
        (filter_outcome, False)) if OpenAI is down or rate-limited.

        Propagates LLM-tier and DB exceptions to the caller (the error
        matrix lives in `classify_and_persist`).
        """
        result = await self._openai.classify_relevance(
            title, snippet, text,
            assets=self._classifier_assets,
            labels=self._instrument_labels,
            cost_tracker=cost_tracker,
            themes=self._themes,
        )
        if result is None:
            await repo.record_llm_call(
                session,
                news_id=news_id,
                model=self._filter_model,
                decision="filter_down_fail_closed",
                run_id=tick_id,
            )
            await session.commit()
            outcome = FilterOutcome(
                decision="filter_down_fail_closed",
                model=self._filter_model,
                confidence=None,
            )
            logger.warning(
                "openai filter down -- fail-closed for news_id=%d", news_id,
            )
            return outcome, False

        # The gate is `impact` — how far the news could move a price — not
        # `confidence`, which only says how sure the model is of its own
        # verdict (run11-09). A model with no impact score degrades to the
        # boolean verdict rather than dropping every article.
        is_relevant = result.relevant and (
            result.impact is None or result.impact >= self._threshold
        )
        decision = "relevant" if is_relevant else "irrelevant"
        await repo.record_llm_call(
            session,
            news_id=news_id,
            model="gpt-4o-mini",
            decision=decision,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
            qwen_confidence=_opt_decimal(result.confidence),
            impact=_opt_decimal(result.impact),
            raw_response={
                "relevant": result.relevant,
                "confidence": result.confidence,
                "impact": result.impact,
            },
            prompt_text=result.prompt_text,
            run_id=tick_id,
        )
        await session.commit()
        outcome = FilterOutcome(
            decision=decision,
            model="gpt-4o-mini",
            confidence=result.confidence,
            impact=result.impact,
        )
        logger.info(
            "openai filter: news=%r decision=%s impact=%s confidence=%s",
            title,
            decision,
            result.impact,
            result.confidence,
        )
        return outcome, is_relevant

    # ── observability ─────────────────────────────────────────────────────

    def _check_asset_mention(self, *, news_id: int, asset: str, text: str) -> None:
        """Log when the classifier picked an epic the article never names.

        Run #11 turned a Bitcoin headline into a `BTTUSD` (BitTorrent) signal.
        run11-01 made the prompt spell the instrument out; this measures how
        often the classifier still invents an asset. Deliberately logs only —
        dropping such classifications would silently change what reaches
        stage 2, and we do not yet know the false-positive rate of the term
        dictionary.

        Silent when the epic has no terms at all: rows loaded before the
        broker name columns existed would otherwise alarm on every article.
        """
        if self._instrument_terms is None:
            return
        terms = self._instrument_terms.get(asset)
        if not terms:
            return
        if asset_is_mentioned(text, terms):
            return
        logger.warning(
            "classification_asset_unmentioned",
            extra={
                "component": "analysis",
                "news_id": news_id,
                "asset": asset,
                "terms": list(terms),
            },
        )

    def _alert(
        self, event: str, *, exc: BaseException, **context: object
    ) -> None:
        """Emit a structured critical alert (ADR-0016 logs-only observability)."""
        logger.exception(
            event,
            extra={
                "event_class": _CRITICAL_ALERT,
                "component": "analysis",
                **context,
                "exc_type": type(exc).__name__,
            },
        )
