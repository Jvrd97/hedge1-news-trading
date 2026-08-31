# [review:need-review] selfreview-02
# summary: unit — the daily report window is the 24 hours behind the fire time,
# and the scheduler dispatches `daily_report` to the report builder.
"""Unit: the scheduled side of the daily report.

No database here. Two things are worth pinning without one: which window a
20:00 tick reports on, and that `job_schedules`' `daily_report` row now
resolves to a handler instead of being inert.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from src.reports.services import DAILY_REPORT_WINDOW_HOURS, daily_window, run_daily_report
from src.scheduler.main import JOB_HANDLERS

FIRE_AT = datetime(2026, 8, 21, 18, 0, tzinfo=UTC)


def test_daily_window_ends_at_the_fire_time() -> None:
    """A 20:00 job reports on the 24 hours behind it, not on a calendar day.

    A calendar day would leave the evening the operator most wants to see
    (20:00 to midnight) out of every report.
    """
    start, end = daily_window(FIRE_AT)

    assert end == FIRE_AT
    assert start == FIRE_AT - timedelta(hours=DAILY_REPORT_WINDOW_HOURS)


def test_daily_window_is_contiguous_across_consecutive_runs() -> None:
    """Yesterday's window ends exactly where today's begins — no gap, no overlap."""
    _, yesterday_end = daily_window(FIRE_AT - timedelta(hours=DAILY_REPORT_WINDOW_HOURS))
    today_start, _ = daily_window(FIRE_AT)

    assert yesterday_end == today_start


def test_scheduler_dispatches_daily_report() -> None:
    assert JOB_HANDLERS["daily_report"] is run_daily_report


async def test_run_daily_report_builds_over_its_own_window() -> None:
    build = AsyncMock()
    session = AsyncMock()
    session_factory = _session_factory(session)

    with (
        patch("src.reports.services.build_report", build),
        patch("src.reports.services.get_sessionmaker", return_value=session_factory),
    ):
        await run_daily_report(now=FIRE_AT)

    build.assert_awaited_once()
    kwargs = build.await_args.kwargs
    assert kwargs["report_type"] == "daily"
    assert (kwargs["period_start"], kwargs["period_end"]) == daily_window(FIRE_AT)


def _session_factory(session: AsyncMock) -> object:
    """A callable standing in for `async_sessionmaker` — one async context manager."""
    context = AsyncMock()
    context.__aenter__.return_value = session
    context.__aexit__.return_value = False
    return lambda: context
