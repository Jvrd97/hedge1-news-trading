# [review:need-review] run11-09-filter-impact-score
# summary: llm_calls records impact and the borderline metric counts against it
"""Data access layer for the analysis module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy import true as sa_true
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import (
    AssetSynthesis,
    ConsiliumTurn,
    ConsiliumVerdict,
    LLMCall,
    NewsClassification,
    Signal,
)
from src.analysis.schemas import (
    Classification,
    Direction,
    Period,
    SignalDTO,
    Synthesis,
    TradeSignal,
)

# analysis joins with news — acceptable cross-module dependency (analysis is downstream of news)
from src.news.models import News

# AI stats tab constants — named so tests and DTOs can import them directly.
DEFAULT_CALLS_LIMIT: int = 100
# A Qwen call counts as "borderline" if its confidence is within this delta of
# the relevance threshold — i.e. the filter decision was a near-miss either way.
BORDERLINE_DELTA: float = 0.05

# Rolling window per Period; None means unbounded ("all").
_PERIOD_WINDOWS: dict[Period, timedelta | None] = {
    Period.DAY: timedelta(hours=24),
    Period.WEEK: timedelta(days=7),
    Period.MONTH: timedelta(days=30),
    Period.ALL: None,
}


@dataclass(frozen=True)
class LLMCallWithNews:
    """An `llm_calls` row joined with its `news` title/url, handed across the
    module boundary (ADR-0003). Consumed by the dashboard AI tab."""

    id: int
    news_id: int
    news_title: str
    news_url: str
    model: str
    decision: str
    qwen_confidence: Decimal | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: Decimal
    raw_response: dict[str, Any] | None
    prompt_text: list[dict[str, Any]] | None
    run_id: int | None
    created_at: datetime


@dataclass(frozen=True)
class RunAnalysisStats:
    """Per-orchestrator-run aggregates owned by the analysis module.

    Built from `llm_calls.run_id` (filter+classifier+synthesis cost since
    Slice 0) and `asset_synthesis.tick_id` (the canonical run→signal link).
    Older runs predating Slice 0 will report partial cost (synthesis only)
    when their `llm_calls.run_id` is still NULL.
    """

    news_count: int
    signals_count: int
    cost_usd_total: Decimal
    llm_calls_count: int


@dataclass(frozen=True)
class PeriodStats:
    """Aggregate stats over `llm_calls` within a rolling window."""

    total_calls: int
    decision_counts: dict[str, int]
    qwen_confidence_min: float | None
    qwen_confidence_avg: float | None
    qwen_confidence_max: float | None
    # Calls whose `impact` — not confidence — sits within BORDERLINE_DELTA of
    # the filter threshold, i.e. the ones a threshold nudge would flip.
    borderline_count: int


@dataclass
class SignalWithNews:
    id: int
    news_id: int
    news_title: str
    news_url: str
    asset: str
    direction: str
    confidence: float
    entry_offset_pct: float
    take_profit_pct: float
    stop_loss_pct: float
    entry_price_estimate: Decimal | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    reasoning: str
    clamped: bool
    quote_fetched_at: datetime | None
    processed_at: datetime | None
    created_at: datetime
    # Joined from the `asset_synthesis` row that produced this signal — populated
    # so the dashboard can deep-link into the chart route without a second round
    # trip. NULL on legacy signals predating the synth/signal split.
    run_id: int | None
    synthesis_id: int | None


def _to_dto(sig: Signal) -> SignalDTO:
    return SignalDTO(
        id=sig.id,
        news_id=sig.news_id,
        asset=sig.asset,
        direction=Direction(sig.direction),
        confidence=sig.confidence,
        entry_offset_pct=sig.entry_offset_pct,
        take_profit_pct=sig.take_profit_pct,
        stop_loss_pct=sig.stop_loss_pct,
        entry_price_estimate=sig.entry_price_estimate,
        take_profit_price=sig.take_profit_price,
        stop_loss_price=sig.stop_loss_price,
        reasoning=sig.reasoning,
        clamped=sig.clamped,
        quote_fetched_at=sig.quote_fetched_at,
        processed_at=sig.processed_at,
        created_at=sig.created_at,
    )


async def has_analysis(session: AsyncSession, news_id: int) -> bool:
    """True if news_id already has any LLM call (idempotency guard)."""
    stmt = select(LLMCall.id).where(LLMCall.news_id == news_id).limit(1)
    result = await session.execute(stmt)
    return result.scalar() is not None


async def list_analyzed_news_ids(session: AsyncSession, news_ids: list[int]) -> set[int]:
    """Subset of `news_ids` that already have >=1 `llm_calls` row.

    "Analyzed" is keyed on news_id (not news_id+epic): one LLM call marks the
    news done. The orchestrator subtracts this from its candidate list to find
    what Phase 2 still has to process.
    """
    if not news_ids:
        return set()
    stmt = select(LLMCall.news_id).where(LLMCall.news_id.in_(news_ids)).distinct()
    result = await session.execute(stmt)
    return {row[0] for row in result.all()}


async def record_llm_call(
    session: AsyncSession,
    *,
    news_id: int,
    model: str,
    decision: str,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    cost_usd: Decimal = Decimal("0"),
    qwen_confidence: Decimal | None = None,
    impact: Decimal | None = None,
    raw_response: dict[str, Any] | None = None,
    prompt_text: list[dict[str, Any]] | None = None,
    run_id: int | None = None,
    synthesis_id: int | None = None,
) -> None:
    session.add(
        LLMCall(
            news_id=news_id,
            model=model,
            decision=decision,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            qwen_confidence=qwen_confidence,
            impact=impact,
            raw_response=raw_response,
            prompt_text=prompt_text,
            run_id=run_id,
            synthesis_id=synthesis_id,
            created_at=datetime.now(UTC),
        )
    )


async def insert_signal(
    session: AsyncSession,
    *,
    news_id: int,
    signal: TradeSignal,
) -> None:
    session.add(
        Signal(
            news_id=news_id,
            asset=signal.asset,
            direction=signal.direction.value,
            confidence=Decimal(str(signal.confidence)),
            entry_offset_pct=Decimal(str(signal.entry_offset_pct)),
            take_profit_pct=Decimal(str(signal.take_profit_pct)),
            stop_loss_pct=Decimal(str(signal.stop_loss_pct)),
            entry_price_estimate=(
                Decimal(str(signal.entry_price_estimate))
                if signal.entry_price_estimate is not None
                else None
            ),
            take_profit_price=(
                Decimal(str(signal.take_profit_price))
                if signal.take_profit_price is not None
                else None
            ),
            stop_loss_price=(
                Decimal(str(signal.stop_loss_price)) if signal.stop_loss_price is not None else None
            ),
            quote_fetched_at=signal.quote_fetched_at,
            reasoning=signal.reasoning,
            clamped=signal.clamped,
            created_at=datetime.now(UTC),
        )
    )


async def insert_classification(
    session: AsyncSession,
    *,
    news_id: int,
    asset: str | None,
    direction: str | None,
    confidence: Decimal | None,
    model: str,
    raw_response: dict[str, Any],
    latency_ms: int,
    cost_usd: Decimal,
    prompt_text: list[dict[str, Any]] | None = None,
) -> None:
    """Append a NewsClassification row.

    UNIQUE(news_id) — caller must catch IntegrityError when re-running a tick.
    Does NOT commit; commit policy is up to the orchestrator.
    """
    session.add(
        NewsClassification(
            news_id=news_id,
            asset=asset,
            direction=direction,
            confidence=confidence,
            model=model,
            raw_response=raw_response,
            prompt_text=prompt_text,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            created_at=datetime.now(UTC),
        )
    )


async def persist_synthesis(
    session: AsyncSession,
    *,
    tick_id: int,
    synthesis: Synthesis,
    primary_news_id: int,
    degraded: bool = False,
    degraded_reason: str | None = None,
) -> tuple[int, int | None]:
    """Write an asset_synthesis row and (when direction != NONE) a signals row.

    Returns `(synthesis_id, signal_id)`; `signal_id` is None when direction is
    NONE. Caller is responsible for committing — both rows are flushed so
    downstream consilium writes can reference `synthesis_id` (consilium-02).

    `primary_news_id` is the news_id stamped on the signal row — synthesized
    signals aggregate multiple news items, so we pick the highest-confidence
    classification's news_id as the representative link (set by the caller).
    """
    signal_id: int | None = None
    if synthesis.direction in ("BUY", "SELL"):
        signal_row = Signal(
            news_id=primary_news_id,
            asset=synthesis.asset,
            direction=synthesis.direction,
            confidence=synthesis.confidence or Decimal("0"),
            # Pct fields are informational metadata only (ADR-0023); the
            # synthesizer reasons in absolute prices, so we leave them at 0.
            entry_offset_pct=Decimal("0"),
            take_profit_pct=Decimal("0"),
            stop_loss_pct=Decimal("0"),
            entry_price_estimate=synthesis.entry_price_estimate,
            take_profit_price=synthesis.take_profit_price,
            stop_loss_price=synthesis.stop_loss_price,
            quote_fetched_at=synthesis.quote_fetched_at,
            reasoning=synthesis.rationale or "stage-2 synthesizer",
            clamped=False,
            created_at=datetime.now(UTC),
        )
        session.add(signal_row)
        await session.flush()
        signal_id = signal_row.id

    synth_row = AssetSynthesis(
        tick_id=tick_id,
        asset=synthesis.asset,
        signal_id=signal_id,
        direction=synthesis.direction if synthesis.direction != "NONE" else None,
        confidence=synthesis.confidence,
        rationale=synthesis.rationale,
        model=synthesis.model,
        raw_response=synthesis.raw_response,
        prompt_text=synthesis.prompt_text,
        latency_ms=synthesis.latency_ms,
        cost_usd=synthesis.cost_usd,
        degraded=degraded,
        degraded_reason=degraded_reason,
        created_at=datetime.now(UTC),
    )
    session.add(synth_row)
    await session.flush()
    return synth_row.id, signal_id


async def write_consilium_turn(
    session: AsyncSession,
    *,
    synthesis_id: int,
    turn_idx: int,
    agent: str,
    role: str,
    content: str,
    model: str,
    tokens_in: int | None,
    tokens_out: int | None,
    cost_usd: Decimal,
    raw_response: dict[str, Any] | None,
) -> None:
    """Append one consilium_turns row. Does NOT commit."""
    session.add(
        ConsiliumTurn(
            synthesis_id=synthesis_id,
            turn_idx=turn_idx,
            agent=agent,
            role=role,
            content=content,
            model=model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cost_usd=cost_usd,
            raw_response=raw_response,
            created_at=datetime.now(UTC),
        )
    )


async def write_consilium_verdict(
    session: AsyncSession,
    *,
    synthesis_id: int,
    agent: str,
    direction: str | None,
    confidence: Decimal | None,
    rationale: str | None,
    has_veto: bool,
) -> None:
    """Append one consilium_verdicts row (PK = synthesis_id+agent). No commit."""
    session.add(
        ConsiliumVerdict(
            synthesis_id=synthesis_id,
            agent=agent,
            direction=direction,
            confidence=confidence,
            rationale=rationale,
            has_veto=has_veto,
        )
    )


@dataclass(frozen=True)
class ConsiliumTurnRow:
    """A persisted consilium_turns row, handed across module boundaries."""

    turn_idx: int
    agent: str
    role: str
    content: str
    model: str
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal
    created_at: datetime


@dataclass(frozen=True)
class ConsiliumVerdictRow:
    """A persisted consilium_verdicts row."""

    agent: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    has_veto: bool


async def fetch_consilium_by_synthesis(
    session: AsyncSession, synthesis_id: int
) -> tuple[list[ConsiliumTurnRow], list[ConsiliumVerdictRow]]:
    """Read every turn (ordered by turn_idx) and verdict for one synthesis."""
    turn_stmt = (
        select(ConsiliumTurn)
        .where(ConsiliumTurn.synthesis_id == synthesis_id)
        .order_by(ConsiliumTurn.turn_idx.asc())
    )
    turn_rows = (await session.execute(turn_stmt)).scalars().all()
    turns = [
        ConsiliumTurnRow(
            turn_idx=r.turn_idx,
            agent=r.agent,
            role=r.role,
            content=r.content,
            model=r.model,
            tokens_in=r.tokens_in,
            tokens_out=r.tokens_out,
            cost_usd=r.cost_usd,
            created_at=r.created_at,
        )
        for r in turn_rows
    ]
    verdict_stmt = (
        select(ConsiliumVerdict)
        .where(ConsiliumVerdict.synthesis_id == synthesis_id)
        .order_by(ConsiliumVerdict.agent.asc())
    )
    verdict_rows = (await session.execute(verdict_stmt)).scalars().all()
    verdicts = [
        ConsiliumVerdictRow(
            agent=r.agent,
            direction=r.direction,
            confidence=r.confidence,
            rationale=r.rationale,
            has_veto=r.has_veto,
        )
        for r in verdict_rows
    ]
    return turns, verdicts


async def fetch_verdicts_for_recent_runs(
    session: AsyncSession, *, runs: int
) -> dict[int, list[ConsiliumVerdictRow]]:
    """Every consilium verdict of the last `runs` orchestrator ticks, grouped
    by synthesis id — the sample the veto calibration report is computed over."""
    recent_ticks = (
        select(AssetSynthesis.tick_id)
        .distinct()
        .order_by(AssetSynthesis.tick_id.desc())
        .limit(runs)
        .scalar_subquery()
    )
    stmt = (
        select(ConsiliumVerdict)
        .join(AssetSynthesis, AssetSynthesis.id == ConsiliumVerdict.synthesis_id)
        .where(AssetSynthesis.tick_id.in_(recent_ticks))
        .order_by(ConsiliumVerdict.synthesis_id.asc(), ConsiliumVerdict.agent.asc())
    )
    grouped: dict[int, list[ConsiliumVerdictRow]] = {}
    for row in (await session.execute(stmt)).scalars().all():
        grouped.setdefault(row.synthesis_id, []).append(
            ConsiliumVerdictRow(
                agent=row.agent,
                direction=row.direction,
                confidence=row.confidence,
                rationale=row.rationale,
                has_veto=row.has_veto,
            )
        )
    return grouped


async def has_classification(session: AsyncSession, news_id: int) -> bool:
    """True if `news_id` already has a NewsClassification row."""
    stmt = select(NewsClassification.id).where(NewsClassification.news_id == news_id).limit(1)
    result = await session.execute(stmt)
    return result.scalar() is not None


async def get_classification_by_news_id(
    session: AsyncSession, news_id: int
) -> Classification | None:
    """Return the persisted Classification for `news_id`, or None.

    Used by the service-layer error matrix to recover a value after an
    IntegrityError on `news_classifications.news_id` (idempotency race).
    """
    stmt = select(NewsClassification).where(NewsClassification.news_id == news_id).limit(1)
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        return None
    return Classification(
        asset=row.asset,
        direction=row.direction,
        confidence=row.confidence,
        model=row.model,
        raw_response=row.raw_response,
        latency_ms=row.latency_ms,
        cost_usd=row.cost_usd,
    )


async def today_cost_usd(session: AsyncSession) -> Decimal:
    """Sum of LLM cost_usd for all calls since midnight UTC today."""
    now_utc = datetime.now(UTC)
    start_of_day = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    stmt = select(func.sum(LLMCall.cost_usd)).where(LLMCall.created_at >= start_of_day)
    result = await session.execute(stmt)
    val = result.scalar()
    return Decimal(str(val)) if val is not None else Decimal("0")


async def list_unprocessed_signals(session: AsyncSession, limit: int = 50) -> list[SignalDTO]:
    """Signals not yet consumed by Phase 3 (processed_at IS NULL), oldest first."""
    stmt = (
        select(Signal).where(Signal.processed_at.is_(None)).order_by(Signal.created_at).limit(limit)
    )
    result = await session.execute(stmt)
    return [_to_dto(sig) for sig in result.scalars()]


async def mark_signal_processed(session: AsyncSession, signal_id: int) -> None:
    """Stamp `processed_at` so the signal is excluded from future Phase 3 pulls."""
    await session.execute(
        update(Signal).where(Signal.id == signal_id).values(processed_at=datetime.now(UTC))
    )


async def list_calls_by_period(
    session: AsyncSession,
    period: Period,
    *,
    limit: int = DEFAULT_CALLS_LIMIT,
    offset: int = 0,
) -> list[LLMCallWithNews]:
    """LLM calls in a rolling window, joined with news title/url, newest first."""
    stmt = (
        select(LLMCall, News.title, News.url)
        .join(News, LLMCall.news_id == News.id)
        .order_by(LLMCall.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    window = _PERIOD_WINDOWS[period]
    if window is not None:
        stmt = stmt.where(LLMCall.created_at >= datetime.now(UTC) - window)

    result = await session.execute(stmt)
    return [
        LLMCallWithNews(
            id=call.id,
            news_id=call.news_id,
            news_title=title,
            news_url=url,
            model=call.model,
            decision=call.decision,
            qwen_confidence=call.qwen_confidence,
            prompt_tokens=call.prompt_tokens,
            completion_tokens=call.completion_tokens,
            cost_usd=call.cost_usd,
            raw_response=call.raw_response,
            prompt_text=call.prompt_text,
            run_id=call.run_id,
            created_at=call.created_at,
        )
        for call, title, url in result.all()
    ]


async def period_stats(session: AsyncSession, period: Period, *, threshold: float) -> PeriodStats:
    """Decision counts + qwen-confidence min/avg/max + borderline count for a window.

    `threshold` is the configured filter threshold; a call is borderline when
    its **impact** is within `BORDERLINE_DELTA` of it. The metric follows the
    gate: since run11-09 the filter decides on `impact`, so counting calls near
    the threshold on `qwen_confidence` would measure a number that no longer
    changes any decision. Rows written before the `impact` column exists are
    NULL and drop out of the count.
    """
    window = _PERIOD_WINDOWS[period]
    # An always-true predicate when unbounded keeps every statement uniform.
    window_filter = (
        LLMCall.created_at >= datetime.now(UTC) - window if window is not None else sa_true()
    )

    count_rows = await session.execute(
        select(LLMCall.decision, func.count()).where(window_filter).group_by(LLMCall.decision)
    )
    decision_counts: dict[str, int] = {row[0]: row[1] for row in count_rows.all()}

    agg_min, agg_avg, agg_max = (
        await session.execute(
            select(
                func.min(LLMCall.qwen_confidence),
                func.avg(LLMCall.qwen_confidence),
                func.max(LLMCall.qwen_confidence),
            ).where(window_filter)
        )
    ).one()

    delta = Decimal(str(BORDERLINE_DELTA))
    threshold_dec = Decimal(str(threshold))
    borderline = (
        await session.execute(
            select(func.count()).where(
                window_filter,
                LLMCall.impact.is_not(None),
                LLMCall.impact >= threshold_dec - delta,
                LLMCall.impact <= threshold_dec + delta,
            )
        )
    ).scalar_one()

    return PeriodStats(
        total_calls=sum(decision_counts.values()),
        decision_counts=decision_counts,
        qwen_confidence_min=float(agg_min) if agg_min is not None else None,
        qwen_confidence_avg=float(agg_avg) if agg_avg is not None else None,
        qwen_confidence_max=float(agg_max) if agg_max is not None else None,
        borderline_count=int(borderline),
    )


async def analysis_stats_for_run(session: AsyncSession, run_id: int) -> RunAnalysisStats:
    """LLM cost + news/signal counts for one orchestrator run.

    Cost has two sources, and they overlap: a consilium turn is written both as
    an `llm_calls` row (carrying `synthesis_id`) and into the synthesis' own
    `cost_usd` total. Summing both columns counted every turn twice, so the sum
    here takes only the rows with no `synthesis_id` — filter and classifier —
    and lets `asset_synthesis` account for the consilium. `llm_calls_count`
    still counts every row: the double-count was in the money, not the calls.

    `news_count` is distinct news_id across `llm_calls` (i.e. how many news
    items the wave-1 fan-out touched in this run). `signals_count` is rows in
    `asset_synthesis` where a signal was actually produced (signal_id IS NOT
    NULL), matching the run-detail UI's "signals created in this run" metric.
    """
    llm_agg = (
        await session.execute(
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (LLMCall.synthesis_id.is_(None), LLMCall.cost_usd),
                            else_=Decimal("0"),
                        )
                    ),
                    Decimal("0"),
                ),
                func.count(LLMCall.id),
                func.count(LLMCall.news_id.distinct()),
            ).where(LLMCall.run_id == run_id)
        )
    ).one()
    llm_cost, llm_calls_count, news_count = llm_agg

    synth_agg = (
        await session.execute(
            select(
                func.coalesce(func.sum(AssetSynthesis.cost_usd), Decimal("0")),
                func.count(AssetSynthesis.signal_id),
            ).where(AssetSynthesis.tick_id == run_id)
        )
    ).one()
    synth_cost, signals_count = synth_agg

    return RunAnalysisStats(
        news_count=int(news_count or 0),
        signals_count=int(signals_count or 0),
        cost_usd_total=Decimal(str(llm_cost)) + Decimal(str(synth_cost)),
        llm_calls_count=int(llm_calls_count or 0),
    )


async def signal_ids_for_run(session: AsyncSession, run_id: int) -> list[int]:
    """Signal ids produced by stage-2 synth during one orchestrator run.

    The dashboard composes this with `execution.execution_stats_for_signal_ids`
    to compute execution rate / win rate per run without crossing module
    boundaries (ADR-0003).
    """
    stmt = select(AssetSynthesis.signal_id).where(
        AssetSynthesis.tick_id == run_id,
        AssetSynthesis.signal_id.is_not(None),
    )
    result = await session.execute(stmt)
    # The WHERE filters NULL signal_ids out, but the column type is nullable
    # — narrow for the type checker.
    return [int(row) for row in result.scalars() if row is not None]


def _signal_with_news_row(
    sig: Signal,
    title: str,
    url: str,
    synthesis_id: int | None,
    run_id: int | None,
) -> SignalWithNews:
    return SignalWithNews(
        id=sig.id,
        news_id=sig.news_id,
        news_title=title,
        news_url=url,
        asset=sig.asset,
        direction=sig.direction,
        confidence=float(sig.confidence),
        entry_offset_pct=float(sig.entry_offset_pct),
        take_profit_pct=float(sig.take_profit_pct),
        stop_loss_pct=float(sig.stop_loss_pct),
        entry_price_estimate=sig.entry_price_estimate,
        take_profit_price=sig.take_profit_price,
        stop_loss_price=sig.stop_loss_price,
        reasoning=sig.reasoning,
        clamped=sig.clamped,
        quote_fetched_at=sig.quote_fetched_at,
        processed_at=sig.processed_at,
        created_at=sig.created_at,
        run_id=run_id,
        synthesis_id=synthesis_id,
    )


async def list_recent_signals_with_news(
    session: AsyncSession, limit: int = 50
) -> list[SignalWithNews]:
    """Return signals joined with news title/url, newest first.

    Also LEFT-joins `asset_synthesis` so each row carries the originating
    `synthesis_id` and `tick_id` (= `run_id`). Powers chart deep-links.
    """
    stmt = (
        select(Signal, News.title, News.url, AssetSynthesis.id, AssetSynthesis.tick_id)
        .join(News, Signal.news_id == News.id)
        .outerjoin(AssetSynthesis, AssetSynthesis.signal_id == Signal.id)
        .order_by(Signal.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [
        _signal_with_news_row(
            sig,
            title,
            url,
            int(syn_id) if syn_id is not None else None,
            int(tick_id) if tick_id is not None else None,
        )
        for sig, title, url, syn_id, tick_id in result.all()
    ]


async def list_signals_by_epic(
    session: AsyncSession, epic: str, *, limit: int = 100
) -> list[SignalWithNews]:
    """Signals filtered to one Capital.com epic (= `signals.asset`), newest first.

    Powers the epic drill-down on the Epics admin UI — caller passes the epic
    string from the tradeable list (the LLM is constrained to that set, so any
    epic in `signals.asset` is also a valid `capital_com_epics.epic`).
    """
    stmt = (
        select(Signal, News.title, News.url, AssetSynthesis.id, AssetSynthesis.tick_id)
        .join(News, Signal.news_id == News.id)
        .outerjoin(AssetSynthesis, AssetSynthesis.signal_id == Signal.id)
        .where(Signal.asset == epic)
        .order_by(Signal.created_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [
        _signal_with_news_row(
            sig,
            title,
            url,
            int(syn_id) if syn_id is not None else None,
            int(tick_id) if tick_id is not None else None,
        )
        for sig, title, url, syn_id, tick_id in result.all()
    ]


@dataclass(frozen=True)
class SynthesisDetail:
    """One `asset_synthesis` row joined with its (optional) linked `signals` row.

    Handed across the module boundary (ADR-0003) so the dashboard never reads
    either table directly. `signal_id` is NULL when the synthesizer returned
    NONE; in that case all signal-side fields below are NULL too.
    """

    synthesis_id: int
    tick_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    model: str
    created_at: datetime
    signal_id: int | None
    signal_take_profit_price: Decimal | None
    signal_stop_loss_price: Decimal | None
    signal_take_profit_pct: Decimal | None
    signal_stop_loss_pct: Decimal | None
    signal_entry_price_estimate: Decimal | None
    signal_reasoning: str | None
    degraded: bool = False
    degraded_reason: str | None = None
    prompt_text: list[dict[str, Any]] | None = None


@dataclass(frozen=True)
class SynthesisSummary:
    """One `asset_synthesis` row reduced to chart-link fields.

    Used by the dashboard run-detail view to render a 📈 button per synthesis.
    Direction is NULL for synthesizer-NONE rows.
    """

    synthesis_id: int
    tick_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    signal_id: int | None
    created_at: datetime


async def list_syntheses_for_run(session: AsyncSession, run_id: int) -> list[SynthesisSummary]:
    """All `asset_synthesis` rows for one orchestrator run, ordered by `created_at` asc."""
    stmt = (
        select(AssetSynthesis)
        .where(AssetSynthesis.tick_id == run_id)
        .order_by(AssetSynthesis.created_at.asc())
    )
    result = await session.execute(stmt)
    return [
        SynthesisSummary(
            synthesis_id=row.id,
            tick_id=row.tick_id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            rationale=row.rationale,
            signal_id=row.signal_id,
            created_at=row.created_at,
        )
        for row in result.scalars()
    ]


async def get_synthesis_detail(session: AsyncSession, synthesis_id: int) -> SynthesisDetail | None:
    """Fetch one `asset_synthesis` row joined with its linked `signals` row."""
    stmt = (
        select(AssetSynthesis, Signal)
        .join(Signal, Signal.id == AssetSynthesis.signal_id, isouter=True)
        .where(AssetSynthesis.id == synthesis_id)
    )
    result = await session.execute(stmt)
    row = result.first()
    if row is None:
        return None
    syn, sig = row
    return SynthesisDetail(
        synthesis_id=syn.id,
        tick_id=syn.tick_id,
        asset=syn.asset,
        direction=syn.direction,
        confidence=syn.confidence,
        rationale=syn.rationale,
        model=syn.model,
        created_at=syn.created_at,
        signal_id=syn.signal_id,
        signal_take_profit_price=sig.take_profit_price if sig else None,
        signal_stop_loss_price=sig.stop_loss_price if sig else None,
        signal_take_profit_pct=sig.take_profit_pct if sig else None,
        signal_stop_loss_pct=sig.stop_loss_pct if sig else None,
        signal_entry_price_estimate=sig.entry_price_estimate if sig else None,
        signal_reasoning=sig.reasoning if sig else None,
        degraded=syn.degraded,
        degraded_reason=syn.degraded_reason,
        prompt_text=syn.prompt_text,
    )


@dataclass(frozen=True)
class RejectedSynthesisRow:
    """Synthesis row whose verdict did NOT produce a downstream signal.

    Used by the chart-markers endpoint to overlay NONE / non-actionable
    decisions on the price chart so the operator can spot cases where the
    system *should* have acted. `confidence` may be NULL for rows the model
    rejected outright.
    """

    synthesis_id: int
    asset: str
    direction: str | None
    confidence: Decimal | None
    decision_ts: datetime


async def list_rejected_syntheses_for_asset_window(
    session: AsyncSession,
    asset: str,
    from_dt: datetime,
    to_dt: datetime,
) -> list[RejectedSynthesisRow]:
    """`asset_synthesis` rows for `asset` in `[from_dt, to_dt]` that produced no signal.

    "Rejected" = the synthesizer returned NONE (signal_id IS NULL). Trades that
    failed downstream still have a signal_id and stay out of this set; the
    operator can find them in the executed-trades markers (FAILED status).
    """
    stmt = (
        select(AssetSynthesis)
        .where(
            AssetSynthesis.asset == asset,
            AssetSynthesis.signal_id.is_(None),
            AssetSynthesis.created_at >= from_dt,
            AssetSynthesis.created_at <= to_dt,
        )
        .order_by(AssetSynthesis.created_at.asc())
    )
    result = await session.execute(stmt)
    return [
        RejectedSynthesisRow(
            synthesis_id=row.id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            decision_ts=row.created_at,
        )
        for row in result.scalars()
    ]


@dataclass(frozen=True)
class ChainClassification:
    """One `news_classifications` row reduced for the chart chain panel."""

    id: int
    news_id: int
    asset: str | None
    direction: str | None
    confidence: Decimal | None
    model: str
    raw_response: dict[str, Any]
    prompt_text: list[dict[str, Any]] | None
    created_at: datetime


async def list_classifications_for_run_and_asset(
    session: AsyncSession, run_id: int, asset: str
) -> list[ChainClassification]:
    """Classification rows whose news fed a synthesis for (run_id, asset).

    Joins `news_classifications` against `llm_calls.run_id` on news_id so we
    only return rows the synthesizer actually saw during this run. Filters
    by classification.asset == asset (the synthesizer's lane).
    """
    stmt = (
        select(NewsClassification)
        .join(LLMCall, LLMCall.news_id == NewsClassification.news_id)
        .where(LLMCall.run_id == run_id, NewsClassification.asset == asset)
        .distinct()
        .order_by(NewsClassification.created_at.asc())
    )
    result = await session.execute(stmt)
    return [
        ChainClassification(
            id=row.id,
            news_id=row.news_id,
            asset=row.asset,
            direction=row.direction,
            confidence=row.confidence,
            model=row.model,
            raw_response=row.raw_response,
            prompt_text=row.prompt_text,
            created_at=row.created_at,
        )
        for row in result.scalars()
    ]


async def entry_price_estimates_by_signal_ids(
    session: AsyncSession, signal_ids: list[int]
) -> dict[int, Decimal | None]:
    """Map `{signal_id: signals.entry_price_estimate}` for the given ids.

    Powers the chart slippage indicator: dashboard subtracts the trade's
    actual fill from the signal's original LLM-emitted estimate. Returns an
    empty map when the input list is empty; absent ids are silently dropped.
    """
    if not signal_ids:
        return {}
    stmt = select(Signal.id, Signal.entry_price_estimate).where(Signal.id.in_(signal_ids))
    result = await session.execute(stmt)
    return {int(sid): estimate for sid, estimate in result.all()}


async def synthesis_ids_by_signal_ids(
    session: AsyncSession, signal_ids: list[int]
) -> dict[int, int]:
    """Map `{signal_id: synthesis_id}` for every synthesis whose signal_id ∈ input.

    Used by the chart-markers endpoint to attach the originating synthesis to
    each executed trade without exposing the `asset_synthesis` table.
    """
    if not signal_ids:
        return {}
    stmt = select(AssetSynthesis.signal_id, AssetSynthesis.id).where(
        AssetSynthesis.signal_id.in_(signal_ids)
    )
    result = await session.execute(stmt)
    return {int(sid): int(syn_id) for sid, syn_id in result.all() if sid is not None}


async def signal_ids_by_epic(session: AsyncSession, epic: str) -> list[int]:
    """All signal ids ever produced for one epic.

    Composed by the dashboard with `execution.execution_stats_for_signal_ids`
    to compute per-epic execution / win rates without exposing the `signals`
    table to the execution module (ADR-0003).
    """
    stmt = select(Signal.id).where(Signal.asset == epic)
    result = await session.execute(stmt)
    return [int(row) for row in result.scalars()]
