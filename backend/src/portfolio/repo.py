"""Data access for the portfolio module."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.portfolio.models import AccountSnapshot


async def insert_snapshot(
    session: AsyncSession,
    *,
    account_id: str,
    currency: str,
    balance: Decimal,
    available: Decimal,
    profit_loss: Decimal,
) -> AccountSnapshot:
    snapshot = AccountSnapshot(
        account_id=account_id,
        currency=currency,
        balance=balance,
        available=available,
        profit_loss=profit_loss,
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


async def latest_snapshot(session: AsyncSession) -> AccountSnapshot | None:
    stmt = select(AccountSnapshot).order_by(AccountSnapshot.synced_at.desc()).limit(1)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_snapshots(
    session: AsyncSession,
    *,
    since: datetime | None = None,
) -> list[AccountSnapshot]:
    """Snapshots ordered by synced_at ascending — the equity curve in time order.

    `since` is inclusive; when omitted, returns the full history. The dashboard
    equity card uses `since=now-N days` for the visible window but separately
    asks for the unbounded series to compute all-time high / low.
    """
    stmt = select(AccountSnapshot).order_by(AccountSnapshot.synced_at.asc())
    if since is not None:
        stmt = stmt.where(AccountSnapshot.synced_at >= since)
    result = await session.execute(stmt)
    return list(result.scalars())
