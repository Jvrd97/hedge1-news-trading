"""Implementation of HealthService — `SELECT 1` against Postgres."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.health.api import HealthStatus


class HealthServiceImpl:
    """Concrete HealthService: runs `SELECT 1` to prove DB connectivity."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def check(self) -> HealthStatus:
        result = await self._session.execute(text("SELECT 1"))
        value = result.scalar_one()
        return HealthStatus(status="ok", db=str(value))
