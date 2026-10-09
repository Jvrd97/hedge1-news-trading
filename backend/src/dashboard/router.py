from __future__ import annotations

# [review:need-review] security-hardening
# summary: broker-session routes take resolved Settings; a Capital.com failure
# is logged with its details and answered with a generic 502 message.
import asyncio
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import (
    Period,
    analysis_stats_for_run,
    entry_price_estimates_by_signal_ids,
    fetch_consilium_by_synthesis,
    get_synthesis_by_id,
    list_analyzed_news_ids,
    list_calls_by_period,
    list_classifications_for_run_and_asset,
    list_recent_analysis,
    list_rejected_syntheses_for_asset_window,
    list_signals_by_epic,
    list_syntheses_for_run,
    period_stats,
    signal_ids_by_epic,
    signal_ids_for_run,
    synthesis_ids_by_signal_ids,
    today_cost_usd,
)
from src.dashboard.dtos import (
    AccountDTO,
    ChartAggregatedDecisionDTO,
    ChartCandleDTO,
    ChartCandlesDTO,
    ChartChainClassificationDTO,
    ChartChainNewsDTO,
    ChartConsiliumTurnDTO,
    ChartConsiliumVerdictDTO,
    ChartDecisionDTO,
    ChartMarkerDTO,
    ChartMarkersDTO,
    ChartRejectedMarkerDTO,
    ChartSynthesisDTO,
    ChartTradeOutcomeDTO,
    EpicStatsDTO,
    EquityPointDTO,
    EquitySeriesDTO,
    LLMCallWithNewsDTO,
    NewsDTO,
    PeriodStatsDTO,
    PnlBucketDTO,
    PnlSeriesDTO,
    RunDetailDTO,
    RunSummaryDTO,
    RunSynthesisDTO,
    SignalDTO,
    TradeDTO,
)
from src.execution.api import (
    execution_stats_for_signal_ids,
    get_trade_for_signal_id,
    list_recent_trades,
    list_trade_markers_for_asset_window,
    realized_pnl_by_period,
)
from src.news.api import (
    CurrentApiNotConfiguredError,
    fetch_and_store_capi,
    list_news_by_ids,
    list_recent_news,
)
from src.orchestrator import progress
from src.orchestrator.api import get_run as get_orchestrator_run
from src.orchestrator.api import list_runs as list_orchestrator_runs
from src.orchestrator.services import run_hourly_chain
from src.portfolio.api import (
    NoSnapshotError,
    latest_account_snapshot,
    list_account_snapshots,
    portfolio_service_cm,
)
from src.scheduler.schedules import InvalidScheduleError, next_run_at
from src.settings import repo as settings_repo
from src.settings.credentials import get_resolved_settings
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_session
from src.shared.docker_logs import (
    DockerUnavailableError,
    container_logs,
    list_services,
)
from src.shared.log_buffer import get_recent_logs

logger = logging.getLogger(__name__)

# Broker exceptions carry response bodies and request details. The client gets
# one of these fixed sentences; the specifics go to the server log.
_BROKER_AUTH_FAILED_DETAIL = "Capital.com authentication failed; see server logs."
_BROKER_TRANSPORT_FAILED_DETAIL = "Capital.com is unreachable or erroring; see server logs."


def _broker_failure(route: str, exc: Exception) -> HTTPException:
    """Log a broker failure in full and build the generic 502 for the client."""
    detail = (
        _BROKER_AUTH_FAILED_DETAIL
        if isinstance(exc, CapitalAuthError)
        else _BROKER_TRANSPORT_FAILED_DETAIL
    )
    logger.warning("broker_call_failed route=%s error=%s: %s", route, type(exc).__name__, exc)
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=detail)

router = APIRouter(tags=["dashboard"])


class FetchNewsResult(BaseModel):
    fetched: int
    total_recent: int


class RunPipelineResult(BaseModel):
    status: str


class FeedItemResult(BaseModel):
    """One news item in the Phase 2 live feed. `result` is null while in flight,
    then a signal verdict (e.g. "BUY 0.80") or a rejection label. `asset` is the
    stage-1 classifier's pick (dynamic tradeable epic) or null.

    `extra="allow"` so per-stage drill-down fields populated by
    `orchestrator.progress.FeedItem` (filter_decision, filter_model,
    filter_confidence, classifier_direction, classifier_confidence) pass
    through to the UI without us re-declaring them here — they were getting
    silently stripped before.
    """

    model_config = ConfigDict(extra="allow")

    news_id: int
    title: str
    snippet: str
    result: str | None
    asset: str | None = None


class ProgressResult(BaseModel):
    """Snapshot of the in-process orchestrator run.

    `extra="allow"` so additions to `orchestrator.progress.ProgressState`
    (classifier_assets, phase_started_at, phase_durations, synth_signals, …)
    reach the UI without a manual mirror here. The previous declared-only
    shape was silently dropping classifier_assets, which forced the Signals
    page onto a hardcoded US500/GOLD/OIL_CRUDE fallback even when the
    tradeable-epics config said otherwise.
    """

    model_config = ConfigDict(extra="allow")

    running: bool
    phase: str
    done: int
    total: int
    started_at: str | None
    finished_at: str | None
    error: str | None
    signals_created: int
    current: FeedItemResult | None
    feed: list[FeedItemResult]
    # Slice 3 of analysis-async-parallelization: assets currently inside a
    # stage-2 synth coroutine. Sorted by the backend for stable rendering.
    wave2_in_flight: list[str] = []


# Holds references to background pipeline tasks so they aren't garbage-collected
# mid-run (asyncio keeps only weak refs to bare tasks).
_background_tasks: set[asyncio.Task[None]] = set()


class DockerServiceInfo(BaseModel):
    name: str
    service: str
    status: str


class DockerLogsResult(BaseModel):
    container: str
    logs: str


class LogEntry(BaseModel):
    timestamp: str
    level: str
    logger: str
    message: str
    extras: dict[str, Any] = {}


_LEVEL_NAMES: tuple[str, ...] = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@router.get("/news", response_model=list[NewsDTO])
async def get_news(
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[NewsDTO]:
    """Recent news, newest first.

    Each row is enriched with `full_text` (scraped article body, may be null)
    and `processed` (True iff the analysis pipeline already recorded an LLM
    call for this news_id). The processed lookup is a single in-list query
    instead of N-per-row.
    """
    rows = await list_recent_news(session, limit)
    analyzed = await list_analyzed_news_ids(session, [n.id for n in rows])
    return [
        NewsDTO(
            id=n.id,
            url=n.url,
            title=n.title,
            snippet=n.snippet,
            source=n.source,
            published_at=n.published_at,
            fetched_at=n.fetched_at,
            full_text=n.full_text,
            processed=n.id in analyzed,
        )
        for n in rows
    ]


@router.get("/signals", response_model=list[SignalDTO])
async def get_signals(
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[SignalDTO]:
    rows = await list_recent_analysis(session, limit)
    return [SignalDTO.from_row(row) for row in rows]


@router.get("/trades", response_model=list[TradeDTO])
async def get_trades(
    limit: int = Query(default=50, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[TradeDTO]:
    """Most recent trades regardless of FSM state, newest first."""
    rows = await list_recent_trades(session, limit)
    return [TradeDTO.from_record(row) for row in rows]


def _parse_period(value: str) -> Period:
    """Validate the `period` query param, returning 400 on an unknown value."""
    try:
        return Period(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"period must be one of {[p.value for p in Period]}",
        ) from exc


@router.get("/llm/calls", response_model=list[LLMCallWithNewsDTO])
async def get_llm_calls(
    period: str = Query(default="24h"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[LLMCallWithNewsDTO]:
    """LLM calls in a rolling window, newest first, joined with news title/url.

    `period=all` is unbounded; `offset` advances the window for "Load more".
    """
    rows = await list_calls_by_period(session, _parse_period(period), limit=limit, offset=offset)
    return [LLMCallWithNewsDTO.from_row(row) for row in rows]


@router.get("/llm/stats", response_model=PeriodStatsDTO)
async def get_llm_stats(
    period: str = Query(default="24h"),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> PeriodStatsDTO:
    """Decision counts + filter-confidence min/avg/max + borderline count for a window."""
    stats = await period_stats(
        session,
        _parse_period(period),
        threshold=settings.filter_relevance_threshold,
    )
    return PeriodStatsDTO.from_row(
        stats,
        spent_today_usd=await today_cost_usd(session),
        daily_budget_usd=Decimal(str(settings.daily_llm_budget_usd)),
    )


@router.get("/account", response_model=AccountDTO)
async def get_account(
    session: AsyncSession = Depends(get_session),
) -> AccountDTO:
    try:
        snapshot = await latest_account_snapshot(session)
    except NoSnapshotError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No account snapshot yet — run `hedge1-cli sync-account`.",
        ) from exc
    return AccountDTO.from_dto(snapshot)


@router.get("/dashboard/equity", response_model=EquitySeriesDTO)
async def get_equity_series(
    days: int = Query(default=30, ge=1, le=365),
    session: AsyncSession = Depends(get_session),
) -> EquitySeriesDTO:
    """Equity-curve series for the dashboard chart.

    `days` bounds the points returned for rendering. ATH / ATL / current are
    computed across the full history so the "all-time" badges stay accurate
    even when the window only shows a short slice.
    """
    since = datetime.now(UTC) - timedelta(days=days)
    full = await list_account_snapshots(session)
    windowed = [s for s in full if s.synced_at >= since]
    points = [
        EquityPointDTO(
            synced_at=s.synced_at,
            equity=s.equity,
            balance=s.balance,
            profit_loss=s.profit_loss,
        )
        for s in windowed
    ]
    if not full:
        return EquitySeriesDTO(
            currency=None,
            points=[],
            ath=None,
            atl=None,
            ath_at=None,
            atl_at=None,
            current=None,
        )
    ath_snap = max(full, key=lambda s: s.equity)
    atl_snap = min(full, key=lambda s: s.equity)
    return EquitySeriesDTO(
        currency=full[-1].currency,
        points=points,
        ath=ath_snap.equity,
        atl=atl_snap.equity,
        ath_at=ath_snap.synced_at,
        atl_at=atl_snap.synced_at,
        current=full[-1].equity,
    )


@router.get("/dashboard/epics/{epic}/stats", response_model=EpicStatsDTO)
async def get_epic_stats(
    epic: str,
    session: AsyncSession = Depends(get_session),
) -> EpicStatsDTO:
    """All-time execution + win-rate stats for one Capital.com epic.

    Composes `analysis.signal_ids_by_epic` + `execution.execution_stats_for_signal_ids`
    per ADR-0003. Returns zeros (not 404) when the epic has no signals yet so
    the UI can render an empty-state card without special-casing.
    """
    sig_ids = await signal_ids_by_epic(session, epic)
    e = await execution_stats_for_signal_ids(session, sig_ids)
    execution_rate = e.filled / len(sig_ids) if sig_ids else None
    win_rate = e.wins / e.closed if e.closed > 0 else None
    return EpicStatsDTO(
        epic=epic,
        signals_count=len(sig_ids),
        intents_count=e.intents_count,
        filled=e.filled,
        closed=e.closed,
        wins=e.wins,
        losses=e.losses,
        realized=e.realized,
        execution_rate=execution_rate,
        win_rate=win_rate,
    )


@router.get("/dashboard/epics/{epic}/signals", response_model=list[SignalDTO])
async def get_epic_signals(
    epic: str,
    limit: int = Query(default=100, ge=1, le=500),
    session: AsyncSession = Depends(get_session),
) -> list[SignalDTO]:
    """All signals ever produced for one epic, newest first."""
    rows = await list_signals_by_epic(session, epic, limit=limit)
    return [SignalDTO.from_row(row) for row in rows]


@router.get("/dashboard/runs", response_model=list[RunSummaryDTO])
async def get_runs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[RunSummaryDTO]:
    """Orchestrator runs paginated, newest first."""
    rows = await list_orchestrator_runs(session, limit=limit, offset=offset)
    return [
        RunSummaryDTO(
            id=r.id,
            started_at=r.started_at,
            finished_at=r.finished_at,
            status=r.status,
            error=r.error,
        )
        for r in rows
    ]


@router.get("/dashboard/runs/{run_id}", response_model=RunDetailDTO)
async def get_run_detail(
    run_id: int,
    session: AsyncSession = Depends(get_session),
) -> RunDetailDTO:
    """Drill-down stats for one run — cost, news/signals counts, execution & win rate.

    Composes three module accessors (orchestrator + analysis + execution) per
    ADR-0003 so no module reads tables it doesn't own.
    """
    run = await get_orchestrator_run(session, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run {run_id} not found",
        )
    a = await analysis_stats_for_run(session, run_id)
    sig_ids = await signal_ids_for_run(session, run_id)
    e = await execution_stats_for_signal_ids(session, sig_ids)
    execution_rate = e.filled / a.signals_count if a.signals_count > 0 else None
    win_rate = e.wins / e.closed if e.closed > 0 else None
    return RunDetailDTO(
        id=run.id,
        started_at=run.started_at,
        finished_at=run.finished_at,
        status=run.status,
        error=run.error,
        news_count=a.news_count,
        signals_count=a.signals_count,
        llm_calls_count=a.llm_calls_count,
        cost_usd_total=a.cost_usd_total,
        intents_count=e.intents_count,
        filled=e.filled,
        closed=e.closed,
        wins=e.wins,
        losses=e.losses,
        realized=e.realized,
        execution_rate=execution_rate,
        win_rate=win_rate,
    )


@router.get("/dashboard/runs/{run_id}/syntheses", response_model=list[RunSynthesisDTO])
async def get_run_syntheses(
    run_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[RunSynthesisDTO]:
    """Per-asset synthesis rows for one run — chart-link target list.

    Returns oldest-first (`asset_synthesis.created_at ASC`). Empty list when
    the run produced no syntheses. 404 surfaces only if the run id itself is
    unknown — checked via `get_orchestrator_run`.
    """
    run = await get_orchestrator_run(session, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Run {run_id} not found",
        )
    rows = await list_syntheses_for_run(session, run_id)
    return [RunSynthesisDTO.from_row(row) for row in rows]


# ── Chart endpoints (chart-tracer-executed-trade-context slice) ─────────────


def _mid(bid: Decimal, ask: Decimal) -> Decimal:
    """Mid price from a `{bid, ask}` Capital.com OHLC sample. Cheap arithmetic
    mean — sufficient for the chart overlay; we don't model spread explicitly."""
    return (bid + ask) / Decimal("2")


@router.get("/dashboard/chart/candles", response_model=ChartCandlesDTO)
async def get_chart_candles(
    asset: str = Query(..., min_length=1, max_length=64),
    from_ts: datetime = Query(..., alias="from"),
    to_ts: datetime = Query(..., alias="to"),
    resolution: str = Query(default="MINUTE_15"),
    settings: Settings = Depends(get_resolved_settings),
) -> ChartCandlesDTO:
    """Proxy Capital.com `/prices/{epic}` for a chart window.

    `asset` is treated as the Capital.com epic (the executor stores them
    identically per executor.py). On a 4xx/5xx broker error we surface a 502
    so the frontend can show its error state without crashing.
    """
    # Capital.com refuses a window that reaches into the future with
    # {"errorCode":"error.invalid.daterange"}, and the chart then renders
    # nothing. Clamping here keeps every client honest, not just our own.
    now = datetime.now(UTC)
    if to_ts.tzinfo is None:
        to_ts = to_ts.replace(tzinfo=UTC)
    if from_ts.tzinfo is None:
        from_ts = from_ts.replace(tzinfo=UTC)
    to_ts = min(to_ts, now)
    if from_ts >= to_ts:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"empty window after clamping to now: from={from_ts} to={to_ts}",
        )
    try:
        async with CapitalClient.create(settings) as capital:
            raw_bars = await capital.get_price_history_window(
                asset,
                resolution=resolution,
                from_dt=from_ts,
                to_dt=to_ts,
            )
    except (CapitalAuthError, CapitalTransportError) as exc:
        raise _broker_failure("chart_candles", exc) from exc
    bars = [
        ChartCandleDTO(
            ts=bar.snapshot_time_utc,
            open=_mid(bar.open_price.bid, bar.open_price.ask),
            high=_mid(bar.high_price.bid, bar.high_price.ask),
            low=_mid(bar.low_price.bid, bar.low_price.ask),
            close=_mid(bar.close_price.bid, bar.close_price.ask),
        )
        for bar in raw_bars
    ]
    return ChartCandlesDTO(
        asset=asset,
        epic=asset,
        resolution=resolution,
        bars=bars,
    )


@router.get("/dashboard/chart/markers", response_model=ChartMarkersDTO)
async def get_chart_markers(
    asset: str = Query(..., min_length=1, max_length=64),
    from_ts: datetime = Query(..., alias="from"),
    to_ts: datetime = Query(..., alias="to"),
    session: AsyncSession = Depends(get_session),
) -> ChartMarkersDTO:
    """Executed-trade markers for `asset` whose entry timestamp falls in the
    `[from, to]` window. Each marker carries its originating synthesis_id
    (null when the synthesis is missing — should not happen for production
    rows but the join is left-outer for safety)."""
    markers = await list_trade_markers_for_asset_window(session, asset, from_ts, to_ts)
    signal_ids = [m.signal_id for m in markers]
    syn_map = await synthesis_ids_by_signal_ids(session, signal_ids)
    estimate_map = await entry_price_estimates_by_signal_ids(session, signal_ids)
    rejected_rows = await list_rejected_syntheses_for_asset_window(
        session, asset, from_ts, to_ts
    )
    return ChartMarkersDTO(
        asset=asset,
        markers=[
            ChartMarkerDTO.from_marker(
                m,
                syn_map.get(m.signal_id),
                estimate_map.get(m.signal_id),
            )
            for m in markers
        ],
        rejected=[ChartRejectedMarkerDTO.from_row(r) for r in rejected_rows],
    )


@router.get("/dashboard/chart/decision/{synthesis_id}", response_model=ChartDecisionDTO)
async def get_chart_decision(
    synthesis_id: int,
    session: AsyncSession = Depends(get_session),
) -> ChartDecisionDTO:
    """Side-panel chain for one synthesis.

    Composes four module reads via Protocol APIs (ADR-0003): synthesis +
    linked signal (`analysis`), trade outcome (`execution`), classifications
    the synthesizer saw (`analysis`), and the news those classifications
    pointed at (`news`). 404 when the synthesis doesn't exist."""
    detail = await get_synthesis_by_id(session, synthesis_id)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Synthesis {synthesis_id} not found",
        )
    trade_dto: ChartTradeOutcomeDTO | None = None
    if detail.signal_id is not None:
        trade = await get_trade_for_signal_id(session, detail.signal_id)
        if trade is not None:
            trade_dto = ChartTradeOutcomeDTO.from_trade(trade)
    classifications = await list_classifications_for_run_and_asset(
        session, detail.tick_id, detail.asset
    )
    news_ids = sorted({c.news_id for c in classifications})
    news_rows = await list_news_by_ids(session, news_ids)
    turns, verdicts = await fetch_consilium_by_synthesis(session, synthesis_id)
    synthesis_dto = ChartSynthesisDTO.from_detail(detail)
    verdict_dtos = [ChartConsiliumVerdictDTO.from_row(v) for v in verdicts]
    aggregated = (
        ChartAggregatedDecisionDTO.derive(synthesis_dto, verdict_dtos)
        if verdict_dtos
        else None
    )
    return ChartDecisionDTO(
        synthesis=synthesis_dto,
        trade=trade_dto,
        news=[ChartChainNewsDTO.from_row(n) for n in news_rows],
        classifications=[
            ChartChainClassificationDTO.from_row(c) for c in classifications
        ],
        consilium_turns=[ChartConsiliumTurnDTO.from_row(t) for t in turns],
        consilium_verdicts=verdict_dtos,
        aggregated_decision=aggregated,
    )


@router.get("/dashboard/pnl", response_model=PnlSeriesDTO)
async def get_pnl_series(
    grain: str = Query(default="month"),
    session: AsyncSession = Depends(get_session),
) -> PnlSeriesDTO:
    """Realized P&L bucketed by month or year for the dashboard P&L chart."""
    if grain not in ("month", "year"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="grain must be 'month' or 'year'",
        )
    buckets = await realized_pnl_by_period(session, grain)  # type: ignore[arg-type]
    bucket_dtos = [
        PnlBucketDTO(
            bucket_start=b.bucket_start,
            realized=b.realized,
            wins=b.wins,
            losses=b.losses,
            closed=b.closed,
        )
        for b in buckets
    ]
    total_realized = sum((b.realized for b in buckets), start=Decimal("0"))
    return PnlSeriesDTO(
        grain=grain,
        buckets=bucket_dtos,
        total_realized=total_realized,
        total_wins=sum(b.wins for b in buckets),
        total_losses=sum(b.losses for b in buckets),
        total_closed=sum(b.closed for b in buckets),
    )


@router.post(
    "/account/sync",
    response_model=AccountDTO,
    status_code=status.HTTP_200_OK,
)
async def sync_account(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_resolved_settings),
) -> AccountDTO:
    """Manual broker sync — opens a Capital.com session, INSERTs one snapshot row.

    Per ADR-0010 the canonical sync trigger is `hedge1-cli sync-account` (cron-driven);
    this endpoint exists so the dashboard can offer a one-click verification flow.
    """
    try:
        async with (
            CapitalClient.create(settings) as capital,
            portfolio_service_cm(session, capital) as svc,
        ):
            snapshot = await svc.sync_from_broker()
    except IncompatibleAccountConfig as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (CapitalAuthError, CapitalTransportError) as exc:
        raise _broker_failure("account_sync", exc) from exc
    return AccountDTO.from_dto(snapshot)


@router.post("/news/fetch", response_model=FetchNewsResult)
async def fetch_news(
    session: AsyncSession = Depends(get_session),
) -> FetchNewsResult:
    """Trigger one Currents API pull (oil + gold) + INSERT new articles. Skips
    LLM analysis.

    Cron-driven equivalent: `hedge1-cli hourly-chain` (which also runs analysis).
    """
    try:
        recent = await fetch_and_store_capi(session)
    except CurrentApiNotConfiguredError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return FetchNewsResult(fetched=len(recent), total_recent=len(recent))


@router.get("/logs", response_model=list[LogEntry])
async def get_logs(
    limit: int = Query(default=200, ge=1, le=500),
    level: str = Query(default="INFO"),
) -> list[LogEntry]:
    """Return recent in-memory log records, newest last.

    The buffer holds up to 500 records and resets on process restart
    (per ADR-0016: stdout is the durable log; this is for live viewing).
    """
    level_upper = level.upper()
    if level_upper not in _LEVEL_NAMES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"level must be one of {_LEVEL_NAMES}",
        )
    min_level = logging.getLevelNamesMapping()[level_upper]
    records = get_recent_logs(limit=limit, min_level=min_level)
    return [LogEntry(**record) for record in records]


@router.post(
    "/orchestrator/run-hourly-chain",
    response_model=RunPipelineResult,
    status_code=status.HTTP_202_ACCEPTED,
)
async def run_pipeline() -> RunPipelineResult:
    """Kick off one full hourly cycle in the background; return immediately.

    The chain (GDELT ingest → Qwen filter → GPT analysis) takes minutes on a
    CPU-bound Ollama, so this returns 202 and the client polls
    GET /api/orchestrator/progress. 409 if a run is already in flight.
    Per ADR-0010 the canonical trigger is `hedge1-cli hourly-chain` (cron).
    """
    if progress.is_running():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A pipeline run is already in progress.",
        )

    async def _runner() -> None:
        try:
            await run_hourly_chain()
        except Exception:
            logger.exception("background_pipeline_run_failed")

    task: asyncio.Task[None] = asyncio.create_task(_runner())
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return RunPipelineResult(status="started")


@router.get("/orchestrator/progress", response_model=ProgressResult)
async def get_progress() -> ProgressResult:
    """Live progress of the most recent / in-flight pipeline run."""
    return ProgressResult(**progress.snapshot())


class ScheduleResult(BaseModel):
    """Hourly-chain schedule view for the dashboard: where we are in the cron."""

    cron_expr: str
    timezone: str
    enabled: bool
    next_run: str | None  # ISO-8601 UTC of the next firing; None when disabled
    last_run_started_at: str | None
    last_run_finished_at: str | None
    seconds_until_next: float | None


HOURLY_CHAIN_JOB = "hourly_chain"


@router.get("/orchestrator/schedule", response_model=ScheduleResult)
async def get_schedule(session: AsyncSession = Depends(get_session)) -> ScheduleResult:
    """Next firing of the hourly chain, derived from the stored schedule.

    The `job_schedules` row is the single source of truth (ADR-0025) — the same
    row the scheduler reads. next_run is re-derived per request rather than
    cached, so wall-clock drift cannot desync the countdown from the scheduler.
    """
    schedules = {s.job_name: s for s in await settings_repo.list_schedules(session)}
    schedule = schedules.get(HOURLY_CHAIN_JOB)
    if schedule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"no schedule row for {HOURLY_CHAIN_JOB!r}",
        )

    now = datetime.now(UTC)
    try:
        next_run = next_run_at(schedule, now)
    except InvalidScheduleError:
        # A row edited straight in SQL must not 500 the whole dashboard.
        next_run = None
    snap = progress.snapshot()
    return ScheduleResult(
        cron_expr=schedule.cron_expr,
        timezone=schedule.timezone,
        enabled=schedule.enabled,
        next_run=next_run.isoformat() if next_run else None,
        last_run_started_at=snap.get("started_at"),
        last_run_finished_at=snap.get("finished_at"),
        seconds_until_next=(next_run - now).total_seconds() if next_run else None,
    )


@router.get("/docker/services", response_model=list[DockerServiceInfo])
async def get_docker_services() -> list[DockerServiceInfo]:
    """List containers in the hedge1 compose project (requires docker socket)."""
    try:
        services = await asyncio.to_thread(list_services)
    except DockerUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    return [DockerServiceInfo(name=s.name, service=s.service, status=s.status) for s in services]


@router.get("/docker/logs", response_model=DockerLogsResult)
async def get_docker_logs(
    container: str = Query(..., min_length=1, max_length=128),
    tail: int = Query(default=200, ge=1, le=1000),
) -> DockerLogsResult:
    """Tail logs of one hedge1-project container. 404 if it's not in the project."""
    try:
        logs = await asyncio.to_thread(container_logs, container, tail=tail)
    except DockerUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except Exception as exc:
        # docker.errors.NotFound (unknown / out-of-project container) and other
        # SDK errors collapse to 404 — the caller asked for something we won't serve.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return DockerLogsResult(container=container, logs=logs)
