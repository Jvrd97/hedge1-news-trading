"""Public Protocol + read-only accessors for the `orchestrator` module (ADR-0003)."""

from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from src.orchestrator import repo
from src.orchestrator.repo import RunSummary


class OrchestratorService(Protocol):
    async def run_hourly_chain(self) -> None: ...


async def list_runs(
    session: AsyncSession, *, limit: int = 50, offset: int = 0
) -> list[RunSummary]:
    """Read-only accessor for the dashboard runs table — newest first."""
    return await repo.list_runs(session, limit=limit, offset=offset)


async def get_run(session: AsyncSession, run_id: int) -> RunSummary | None:
    """Read-only accessor for the dashboard run-detail page."""
    return await repo.get_run(session, run_id)


__all__ = [
    "OrchestratorService",
    "RunSummary",
    "get_run",
    "list_runs",
]
