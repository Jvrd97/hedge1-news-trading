"""Data access for the orchestrator module — one row per Phase 2/3 tick."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.orchestrator.models import OrchestratorRun

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"


@dataclass(frozen=True)
class RunSummary:
    """One orchestrator run, summarized for the dashboard runs table."""

    id: int
    started_at: datetime
    finished_at: datetime | None
    status: str
    error: str | None


def _to_summary(row: OrchestratorRun) -> RunSummary:
    return RunSummary(
        id=row.id,
        started_at=row.started_at,
        finished_at=row.finished_at,
        status=row.status,
        error=row.error,
    )


async def create_run(session: AsyncSession) -> int:
    """Insert a `running` row and commit. Returns the tick_id."""
    row = OrchestratorRun(started_at=datetime.now(UTC), status=RUNNING)
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row.id


async def mark_completed(session: AsyncSession, tick_id: int) -> None:
    await session.execute(
        update(OrchestratorRun)
        .where(OrchestratorRun.id == tick_id)
        .values(status=COMPLETED, finished_at=datetime.now(UTC))
    )
    await session.commit()


async def mark_failed(session: AsyncSession, tick_id: int, error: str) -> None:
    await session.execute(
        update(OrchestratorRun)
        .where(OrchestratorRun.id == tick_id)
        .values(status=FAILED, finished_at=datetime.now(UTC), error=error)
    )
    await session.commit()


async def list_runs(
    session: AsyncSession, *, limit: int = 50, offset: int = 0
) -> list[RunSummary]:
    """Orchestrator runs newest first, paginated."""
    stmt = (
        select(OrchestratorRun)
        .order_by(OrchestratorRun.started_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return [_to_summary(row) for row in result.scalars()]


async def get_run(session: AsyncSession, run_id: int) -> RunSummary | None:
    """One run by id, or None if missing."""
    row = await session.get(OrchestratorRun, run_id)
    return None if row is None else _to_summary(row)


async def get_previous_run(
    session: AsyncSession, current_run_id: int
) -> RunSummary | None:
    """Most recent run strictly older than `current_run_id`, or None.

    Used by `run_hourly_chain` to derive the news-fetch window. `create_run`
    commits the current row before this query runs, so the filter must be
    `id <` — comparing on `started_at` alone would self-match if two ticks
    landed on the same wall-clock microsecond (test envs especially).
    """
    stmt = (
        select(OrchestratorRun)
        .where(OrchestratorRun.id < current_run_id)
        .order_by(OrchestratorRun.id.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    return None if row is None else _to_summary(row)
