"""Data access for the portfolio module."""

from __future__ import annotations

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
