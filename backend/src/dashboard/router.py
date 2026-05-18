from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import (
    Period,
    list_analyzed_news_ids,
    list_calls_by_period,
    list_recent_analysis,
    period_stats,
)
from src.dashboard.dtos import (
    AccountDTO,
    LLMCallWithNewsDTO,
    NewsDTO,
    PeriodStatsDTO,
    SignalDTO,
    TradeDTO,
)
from src.execution.api import list_recent_trades
from src.news.api import (
    CurrentApiNotConfiguredError,
    fetch_and_store_capi,
    list_recent_news,
)
from src.orchestrator import progress
from src.orchestrator.services import run_hourly_chain
from src.portfolio.api import NoSnapshotError, latest_account_snapshot, portfolio_service_cm
from src.scheduler.main import CRON_EXPR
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
    rows = await list_calls_by_period(
        session, _parse_period(period), limit=limit, offset=offset
    )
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
    return PeriodStatsDTO.from_row(stats)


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


@router.post(
    "/account/sync",
    response_model=AccountDTO,
    status_code=status.HTTP_200_OK,
)
async def sync_account(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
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
    except CapitalAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com auth failed: {exc}",
        ) from exc
    except CapitalTransportError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com transport error: {exc}",
        ) from exc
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
    next_run: str  # ISO-8601 UTC of the next firing
    last_run_started_at: str | None
    last_run_finished_at: str | None
    seconds_until_next: float


@router.get("/orchestrator/schedule", response_model=ScheduleResult)
async def get_schedule() -> ScheduleResult:
    """Compute next-firing time of the hourly chain on demand.

    The cron expression is the single source of truth (ADR-0021) — we re-derive
    next_run from it rather than caching, so wall-clock drift can't desync the
    dashboard countdown from the scheduler.
    """
    now = datetime.now(UTC)
    next_run: datetime = croniter(CRON_EXPR, now).get_next(datetime)
    snap = progress.snapshot()
    return ScheduleResult(
        cron_expr=CRON_EXPR,
        next_run=next_run.isoformat(),
        last_run_started_at=snap.get("started_at"),
        last_run_finished_at=snap.get("finished_at"),
        seconds_until_next=(next_run - now).total_seconds(),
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
    return [
        DockerServiceInfo(name=s.name, service=s.service, status=s.status)
        for s in services
    ]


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
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return DockerLogsResult(container=container, logs=logs)
