# [review:need-review] news-themes
# summary: integration tests for the job_schedules rows — hourly_chain is now
# seeded hourly (f2a3b4c5d6e7).
"""Integration: the `job_schedules` rows and the endpoints over them.

What these lock down:
  * the migration seeds exactly the three jobs, with `hourly_chain` carrying
    the cadence that used to be a constant in the scheduler module
  * an update validates the cron expression and the zone before it is stored,
    so the scheduler never reads a row it cannot turn into firing times
  * `record_run` stamps the slot, which is what keeps one slot from firing twice
  * the API rejects garbage with a readable message instead of a 500
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from src.scheduler.schedules import InvalidScheduleError
from src.settings import repo
from src.settings.models import JobScheduleRow
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

SEEDED_JOBS = ("daily_report", "hourly_chain", "weekly_report")
EDITABLE_JOB = "weekly_report"


@pytest_asyncio.fixture
async def restore_editable_job(db_session: AsyncSession) -> AsyncIterator[None]:
    """Put `weekly_report` back the way the migration seeded it.

    The suite shares one database, so a test that edits a schedule must not
    leak that edit into the next one.
    """
    yield
    await repo.update_schedule(
        db_session,
        EDITABLE_JOB,
        cron_expr="0 20 * * 0",
        timezone="Europe/Berlin",
        enabled=False,
    )
    row = await db_session.get(JobScheduleRow, EDITABLE_JOB)
    assert row is not None
    row.last_run_at = None
    await db_session.commit()


async def test_migration_seeds_the_three_known_jobs(db_session: AsyncSession) -> None:
    schedules = await repo.list_schedules(db_session)

    assert tuple(s.job_name for s in schedules) == SEEDED_JOBS


async def test_hourly_chain_keeps_the_cadence_that_was_hardcoded(
    db_session: AsyncSession,
) -> None:
    schedules = {s.job_name: s for s in await repo.list_schedules(db_session)}

    hourly = schedules["hourly_chain"]
    # Every six hours as seeded, then hourly since f2a3b4c5d6e7.
    assert hourly.cron_expr == "0 * * * *"
    assert hourly.timezone == "UTC"
    assert hourly.enabled is True


async def test_a_report_job_is_enabled_once_it_has_a_handler(
    db_session: AsyncSession,
) -> None:
    """`daily_report` was seeded disabled and switched on by the slice that
    gave it a handler; `weekly_report` still waits for its own."""
    schedules = {s.job_name: s for s in await repo.list_schedules(db_session)}

    assert schedules["daily_report"].enabled is True
    assert schedules["weekly_report"].enabled is False
    assert schedules["daily_report"].timezone == "Europe/Berlin"


async def test_update_stores_the_new_expression(
    db_session: AsyncSession, restore_editable_job: None
) -> None:
    updated = await repo.update_schedule(
        db_session,
        EDITABLE_JOB,
        cron_expr="15 7 * * 1",
        timezone="UTC",
        enabled=True,
    )

    assert updated is not None
    assert updated.cron_expr == "15 7 * * 1"
    reread = {s.job_name: s for s in await repo.list_schedules(db_session)}
    assert reread[EDITABLE_JOB].cron_expr == "15 7 * * 1"
    assert reread[EDITABLE_JOB].enabled is True


async def test_update_of_an_unknown_job_returns_none(db_session: AsyncSession) -> None:
    result = await repo.update_schedule(
        db_session, "no_such_job", cron_expr="0 * * * *", timezone="UTC", enabled=True
    )

    assert result is None


async def test_update_refuses_an_invalid_cron_expression(db_session: AsyncSession) -> None:
    with pytest.raises(InvalidScheduleError, match="cron"):
        await repo.update_schedule(
            db_session, EDITABLE_JOB, cron_expr="99 * * * *", timezone="UTC", enabled=True
        )

    unchanged = {s.job_name: s for s in await repo.list_schedules(db_session)}
    assert unchanged[EDITABLE_JOB].cron_expr == "0 20 * * 0"


async def test_update_refuses_an_unknown_timezone(db_session: AsyncSession) -> None:
    with pytest.raises(InvalidScheduleError, match="time zone"):
        await repo.update_schedule(
            db_session,
            EDITABLE_JOB,
            cron_expr="0 20 * * 0",
            timezone="Mars/Olympus_Mons",
            enabled=True,
        )


async def test_record_run_stamps_the_slot(
    db_session: AsyncSession, restore_editable_job: None
) -> None:
    fire_at = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)

    await repo.record_run(db_session, EDITABLE_JOB, fire_at)

    stored = {s.job_name: s for s in await repo.list_schedules(db_session)}
    assert stored[EDITABLE_JOB].last_run_at == fire_at


@pytest_asyncio.fixture
async def client(database_url: str) -> AsyncIterator[AsyncClient]:
    """ASGI client wired to the testcontainer Postgres via env-cached settings."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as http:
        yield http


async def test_get_lists_every_schedule_with_its_next_run(client: AsyncClient) -> None:
    response = await client.get("/api/settings/schedules")

    assert response.status_code == 200
    payload = response.json()
    assert tuple(item["job_name"] for item in payload) == SEEDED_JOBS
    hourly = next(item for item in payload if item["job_name"] == "hourly_chain")
    assert hourly["next_run_at"] is not None
    disabled = next(item for item in payload if item["job_name"] == "weekly_report")
    assert disabled["next_run_at"] is None


async def test_put_updates_a_schedule(
    client: AsyncClient, restore_editable_job: None
) -> None:
    response = await client.put(
        f"/api/settings/schedules/{EDITABLE_JOB}",
        json={"cron_expr": "30 9 * * 1", "timezone": "UTC", "enabled": True},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["cron_expr"] == "30 9 * * 1"
    assert body["next_run_at"] is not None


async def test_put_rejects_an_invalid_cron_expression(client: AsyncClient) -> None:
    response = await client.put(
        f"/api/settings/schedules/{EDITABLE_JOB}",
        json={"cron_expr": "every friday", "timezone": "UTC", "enabled": True},
    )

    assert response.status_code == 422
    assert "cron" in response.json()["detail"]


async def test_put_rejects_an_unknown_timezone(client: AsyncClient) -> None:
    response = await client.put(
        f"/api/settings/schedules/{EDITABLE_JOB}",
        json={"cron_expr": "0 20 * * 0", "timezone": "Mars/Olympus_Mons", "enabled": True},
    )

    assert response.status_code == 422
    assert "time zone" in response.json()["detail"]


async def test_put_to_an_unknown_job_is_404(client: AsyncClient) -> None:
    response = await client.put(
        "/api/settings/schedules/no_such_job",
        json={"cron_expr": "0 20 * * 0", "timezone": "UTC", "enabled": True},
    )

    assert response.status_code == 404
