# [review:need-review] news-themes
# summary: integration — the scheduler loop fires from a real job_schedules row;
# the seeded hourly_chain cadence is now hourly.
"""Integration: the scheduler against a real `job_schedules` table.

Boundary per the ticket: the database is real, croniter and zoneinfo are real,
and only "now" is supplied by the test. The job handler is a mock, because
what is under test is the timing decision, not the trading chain.

What these lock down:
  * a run is triggered by the stored row, not by anything in the module
  * an edit is visible to the loop on the next iteration — no restart
  * `enabled: false` stops the runs and keeps the row
  * a row in Europe/Berlin fires at 20:00 local on both sides of the DST switch
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.scheduler.main import (
    JOB_HANDLERS,
    POLL_INTERVAL_SECONDS,
    load_schedules,
    run_due_jobs,
    sleep_seconds,
)
from src.scheduler.schedules import next_run_at
from src.settings import repo
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker

JOB = "hourly_chain"
# Seeded by d8e9f0a1b2c3 as every six hours, moved to hourly by f2a3b4c5d6e7.
SEEDED_CRON = "0 * * * *"


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def scheduler_db(test_engine: AsyncEngine) -> AsyncIterator[None]:
    """Point the scheduler's own session factory at the testcontainer.

    The scheduler opens its own sessions rather than taking one from FastAPI,
    so the cached engine has to be rebuilt against the test database. The
    `hourly_chain` row is restored afterwards: the suite shares one database.
    """
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    yield
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE job_schedules"
                " SET cron_expr = :cron, timezone = 'UTC', enabled = true, last_run_at = NULL"
                " WHERE job_name = :job"
            ),
            {"cron": SEEDED_CRON, "job": JOB},
        )
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


async def _set_schedule(cron_expr: str, timezone: str, *, enabled: bool) -> None:
    session_factory = get_sessionmaker()
    async with session_factory() as session:
        await repo.update_schedule(
            session, JOB, cron_expr=cron_expr, timezone=timezone, enabled=enabled
        )


async def _stored_last_run_at() -> datetime | None:
    schedules = {s.job_name: s for s in await load_schedules()}
    return schedules[JOB].last_run_at


async def test_run_is_triggered_by_the_stored_row(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 12 * * *", "UTC", enabled=True)
    chain = AsyncMock()

    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        await run_due_jobs(await load_schedules(), datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC))

    chain.assert_awaited_once()
    assert await _stored_last_run_at() == datetime(2026, 5, 14, 12, 0, tzinfo=UTC)


async def test_a_claimed_slot_does_not_fire_twice(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 12 * * *", "UTC", enabled=True)
    chain = AsyncMock()
    now = datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC)

    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        await run_due_jobs(await load_schedules(), now)
        # Second iteration of the loop, same slot: the stamp is already in.
        await run_due_jobs(await load_schedules(), now)

    assert chain.await_count == 1


async def _next_run(now: datetime) -> datetime | None:
    schedules = {s.job_name: s for s in await load_schedules()}
    return next_run_at(schedules[JOB], now)


async def test_edit_is_picked_up_without_a_restart(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 12 * * *", "UTC", enabled=True)
    now = datetime(2026, 5, 14, 9, 0, tzinfo=UTC)
    assert await _next_run(now) == datetime(2026, 5, 14, 12, 0, tzinfo=UTC)

    # The operator saves a new expression in the settings UI. Nothing restarts:
    # the next loop iteration re-reads the table and lands on the new moment.
    await _set_schedule("5 9 * * *", "UTC", enabled=True)
    assert await _next_run(now) == datetime(2026, 5, 14, 9, 5, tzinfo=UTC)

    chain = AsyncMock()
    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        await run_due_jobs(await load_schedules(), datetime(2026, 5, 14, 9, 5, 1, tzinfo=UTC))

    chain.assert_awaited_once()
    assert await _stored_last_run_at() == datetime(2026, 5, 14, 9, 5, tzinfo=UTC)


async def test_sleep_never_outlasts_the_poll_interval(test_engine: AsyncEngine) -> None:
    # The cap is what bounds how long a saved edit stays unnoticed.
    await _set_schedule(SEEDED_CRON, "UTC", enabled=True)

    slept = sleep_seconds(await load_schedules(), datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC))

    assert slept == POLL_INTERVAL_SECONDS


async def test_disabled_row_stops_the_run_and_survives(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 12 * * *", "UTC", enabled=False)
    chain = AsyncMock()

    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        await run_due_jobs(await load_schedules(), datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC))

    chain.assert_not_awaited()
    stored = {s.job_name: s for s in await load_schedules()}
    assert stored[JOB].cron_expr == "0 12 * * *"
    assert stored[JOB].enabled is False


async def test_berlin_evening_fires_at_local_20_00_in_summer(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 20 * * *", "Europe/Berlin", enabled=True)
    chain = AsyncMock()

    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        # 18:00 UTC == 20:00 CEST.
        await run_due_jobs(await load_schedules(), datetime(2026, 7, 15, 17, 59, tzinfo=UTC))
        chain.assert_not_awaited()
        await run_due_jobs(await load_schedules(), datetime(2026, 7, 15, 18, 0, 1, tzinfo=UTC))

    chain.assert_awaited_once()


async def test_berlin_evening_fires_at_local_20_00_in_winter(test_engine: AsyncEngine) -> None:
    await _set_schedule("0 20 * * *", "Europe/Berlin", enabled=True)
    chain = AsyncMock()

    with patch.dict(JOB_HANDLERS, {JOB: chain}):
        # 19:00 UTC == 20:00 CET — one hour later than in July, same local time.
        await run_due_jobs(await load_schedules(), datetime(2026, 1, 15, 18, 0, 1, tzinfo=UTC))
        chain.assert_not_awaited()
        await run_due_jobs(await load_schedules(), datetime(2026, 1, 15, 19, 0, 1, tzinfo=UTC))

    chain.assert_awaited_once()
