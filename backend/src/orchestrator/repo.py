"""Data access for the orchestrator module — one row per Phase 2/3 tick."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from src.orchestrator.models import OrchestratorRun

RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"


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
