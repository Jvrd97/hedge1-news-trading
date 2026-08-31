# [review:need-review] selfreview-01
# summary: the job_schedules migration applies, seeds three rows, rolls back and
# re-applies cleanly.
"""Integration: the `job_schedules` migration is reversible.

Downgrades one revision (dropping the table), asserts it is gone, then
upgrades back to head and asserts the three seeded rows return — leaving the
shared session schema at head for the rest of the suite.

Alembic's env.py drives its own `asyncio.run`, so the command calls run in a
worker thread (via `asyncio.to_thread`) to avoid nesting event loops; the
schema checks use the async engine on the test's own loop.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_ROOT = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"

_DOWN_REVISION = "c7d8e9f0a1b2"
_SEEDED_JOBS = ("daily_report", "hourly_chain", "weekly_report")


def _cfg(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


async def _table_exists(database_url: str) -> bool:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables"
                    " WHERE table_name = 'job_schedules'"
                )
            )
            return result.scalar() is not None
    finally:
        await engine.dispose()


async def _seeded_jobs(database_url: str) -> tuple[str, ...]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT job_name FROM job_schedules ORDER BY job_name")
            )
            return tuple(str(row[0]) for row in result)
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("_apply_migrations")
async def test_job_schedules_migration_down_then_up(database_url: str) -> None:
    cfg = _cfg(database_url)
    assert await _table_exists(database_url)
    assert await _seeded_jobs(database_url) == _SEEDED_JOBS

    try:
        await asyncio.to_thread(command.downgrade, cfg, _DOWN_REVISION)
        assert not await _table_exists(database_url), "job_schedules should be dropped"
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")

    assert await _table_exists(database_url)
    assert await _seeded_jobs(database_url) == _SEEDED_JOBS
