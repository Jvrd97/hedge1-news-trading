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

async def set_epic_tradeable(session: AsyncSession, epic_name: str, tradeable: bool) -> None:
    stmt = (
        select(CapitalComEpic)
        .where(CapitalComEpic.epic == epic_name)
        .with_for_update()
    )
    result = await session.execute(stmt)
    epic = result.scalar_one_or_none()
    if epic is None:
        raise ValueError(f"Epic '{epic_name}' not found")
    epic.tradeable = tradeable
    await session.commit()
