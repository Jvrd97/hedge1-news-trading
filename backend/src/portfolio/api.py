"""Public API for the `portfolio` module (ADR-0003, ADR-0020).

Money-only: snapshots `balance / available / profit_loss / equity = balance + profit_loss`.
Open positions live in `execution`, never here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from src.portfolio import repo
from src.portfolio.schemas import AccountSnapshotDTO, NoSnapshotError
from src.portfolio.services import PortfolioServiceImpl, snapshot_to_dto

if TYPE_CHECKING:
    from src.shared.clients.capital_com import CapitalClient


class PortfolioService(Protocol):
    async def snapshot_account(self) -> AccountSnapshotDTO: ...

    async def sync_from_broker(self) -> AccountSnapshotDTO: ...


@asynccontextmanager
async def portfolio_service_cm(
    session: AsyncSession,
    capital_client: CapitalClient,
) -> AsyncIterator[PortfolioService]:
    yield PortfolioServiceImpl(session=session, capital_client=capital_client)


async def latest_account_snapshot(session: AsyncSession) -> AccountSnapshotDTO:
    """Read-only accessor for downstream modules (e.g. dashboard).

    Raises NoSnapshotError if no snapshot has been persisted yet.
    """
    row = await repo.latest_snapshot(session)
    if row is None:
        raise NoSnapshotError("No account snapshot persisted yet.")
    return snapshot_to_dto(row)


async def list_account_snapshots(
    session: AsyncSession,
    *,
    since: datetime | None = None,
) -> list[AccountSnapshotDTO]:
    """Equity-curve series, oldest first. Empty list when no snapshots exist.

    Cross-module accessor for the dashboard equity card (ADR-0003): the
    dashboard never reads `account_snapshots` directly. `since` filters the
    window — callers pass `None` to derive all-time high/low.
    """
    rows = await repo.list_snapshots(session, since=since)
    return [snapshot_to_dto(row) for row in rows]


__all__ = [
    "AccountSnapshotDTO",
    "NoSnapshotError",
    "PortfolioService",
    "latest_account_snapshot",
    "list_account_snapshots",
    "portfolio_service_cm",
]
