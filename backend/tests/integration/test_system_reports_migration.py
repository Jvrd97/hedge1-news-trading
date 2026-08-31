# [review:need-review] selfreview-05
# summary: the report migrations are reversible — down drops system_reports and
# report_settings and puts daily_report back to disabled, up restores all three.
"""Integration: the `system_reports` migration goes down and up cleanly.

The migration does two things, so the rollback has to undo both: it creates
the table and it switches the seeded `daily_report` schedule on. Leaving the
job enabled after a downgrade would have the scheduler calling a handler that
the rolled-back code no longer has.

`report_settings` (selfreview-05) sits above `system_reports` in the chain, so
the same round trip covers it: the walk down passes through its downgrade and
the walk back up through its upgrade.

Alembic's env.py drives its own `asyncio.run`, so the command calls run in a
worker thread; the schema checks use the async engine on the test's own loop.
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

_DOWN_REVISION = "d8e9f0a1b2c3"


def _cfg(database_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


async def _table_exists(database_url: str, table: str = "system_reports") -> bool:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT 1 FROM information_schema.tables"
                    " WHERE table_name = :table"
                ),
                {"table": table},
            )
            return result.scalar() is not None
    finally:
        await engine.dispose()


async def _daily_report_enabled(database_url: str) -> bool:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT enabled FROM job_schedules WHERE job_name = 'daily_report'")
            )
            return bool(result.scalar_one())
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("_apply_migrations")
async def test_the_report_migrations_go_down_then_up(database_url: str) -> None:
    cfg = _cfg(database_url)
    assert await _table_exists(database_url)
    assert await _table_exists(database_url, "report_settings")
    assert await _daily_report_enabled(database_url) is True

    try:
        await asyncio.to_thread(command.downgrade, cfg, _DOWN_REVISION)
        assert not await _table_exists(database_url), "system_reports should be dropped"
        assert not await _table_exists(database_url, "report_settings"), (
            "report_settings should be dropped"
        )
        assert await _daily_report_enabled(database_url) is False
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")

    assert await _table_exists(database_url)
    assert await _table_exists(database_url, "report_settings")
    assert await _daily_report_enabled(database_url) is True
