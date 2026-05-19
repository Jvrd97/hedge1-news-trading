"""Data access for the portfolio module."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.shared.clients.capital_com.models import CapitalComEpic


async def get_all_epics(session: AsyncSession) -> list[CapitalComEpic]:
    stmt = select(CapitalComEpic)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_epic_by_name(session: AsyncSession, epic_name: str) -> CapitalComEpic | None:
    stmt = select(CapitalComEpic).where(CapitalComEpic.epic == epic_name)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_tradeable_epics(session: AsyncSession) -> list[CapitalComEpic]:
    stmt = select(CapitalComEpic).where(CapitalComEpic.tradeable.is_(True))
    result = await session.execute(stmt)
    return list(result.scalars().all())

async def get_leverage_for_epic(session: AsyncSession, epic_name: str) -> int | None:
    stmt = select(CapitalComEpic.leverage).where(CapitalComEpic.epic == epic_name)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def update_epic(
    session: AsyncSession,
    epic_name: str,
    *,
    tradeable: bool | None = None,
    keyword: str | None = None,
    leverage: int | None = None,
) -> CapitalComEpic:
    """Partial update — only fields with non-None args are written. Empty
    string keyword is treated as "clear" (stored as NULL) so the UI can wipe a
    keyword by submitting an empty input.
    """
    stmt = (
        select(CapitalComEpic)
        .where(CapitalComEpic.epic == epic_name)
        .with_for_update()
    )
    result = await session.execute(stmt)
    epic = result.scalar_one_or_none()
    if epic is None:
        raise ValueError(f"Epic '{epic_name}' not found")
    if tradeable is not None:
        epic.tradeable = tradeable
    if keyword is not None:
        epic.keyword = keyword.strip() or None
    if leverage is not None:
        epic.leverage = leverage
    await session.commit()
    await session.refresh(epic)
    return epic
