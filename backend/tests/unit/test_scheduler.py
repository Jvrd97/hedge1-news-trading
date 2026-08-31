# [review:need-review] selfreview-02
# summary: unit tests for the scheduler loop reading job_schedules; the wired-
# handler assertion now expects daily_report alongside hourly_chain.
"""Unit: the scheduler loop. Pure, zero I/O — the repo calls are patched out.

The scheduler is timing-only (ADR-0021): business logic and the advisory lock
live inside the job handlers. So what has to be proven here is that the loop
takes its cadence from the rows it is handed, dispatches by `job_name`, never
sleeps past the poll interval (which is what makes a UI edit land without a
restart), and that no single broken row or dead database ends the loop.

Time is not frozen: schedules are built so that "due" and "not due" hold at
any real `now` — a minutely expression has always just fired, a once-a-year
one has not.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import src.scheduler.main as scheduler_main
from src.scheduler.main import (
    JOB_HANDLERS,
    MIN_SLEEP_SECONDS,
    POLL_INTERVAL_SECONDS,
    run_due_jobs,
    run_scheduler,
    sleep_seconds,
)
from src.scheduler.schedules import MISSED_TICK_GRACE_SECONDS, JobSchedule

# Every minute: the previous slot is always within the grace window, so this
# row is due no matter when the test runs.
ALWAYS_DUE = JobSchedule("hourly_chain", "* * * * *", "UTC", enabled=True)
# 1 January only: the previous slot is months old, so this row is never due.
NEVER_DUE = JobSchedule("hourly_chain", "0 0 1 1 *", "UTC", enabled=True)


def test_cron_expr_constant_is_gone() -> None:
    # The cadence lives in `job_schedules` now (ADR-0025). A leftover constant
    # would be a second source of truth.
    assert not hasattr(scheduler_main, "CRON_EXPR")


def test_only_jobs_with_code_behind_them_are_wired() -> None:
    # `weekly_report` is still seeded disabled and gets its handler in slice 07;
    # a row without a handler is inert, not an error.
    assert set(JOB_HANDLERS) == {"hourly_chain", "daily_report"}


def test_poll_interval_stays_inside_the_grace_window() -> None:
    # A slot landing between two polls must still be recognised as due.
    assert POLL_INTERVAL_SECONDS < MISSED_TICK_GRACE_SECONDS


def test_sleep_is_capped_at_the_poll_interval() -> None:
    # Six hours away, but the loop still wakes up to re-read the table.
    far_off = JobSchedule("hourly_chain", "0 */6 * * *", "UTC", enabled=True)
    now = datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC)

    assert sleep_seconds([far_off], now) == POLL_INTERVAL_SECONDS


def test_sleep_shortens_to_the_nearest_slot() -> None:
    soon = JobSchedule("hourly_chain", "0 */6 * * *", "UTC", enabled=True)
    now = datetime(2026, 5, 14, 17, 59, 50, tzinfo=UTC)

    assert sleep_seconds([soon], now) == 10.0


def test_sleep_ignores_disabled_rows() -> None:
    disabled = JobSchedule("daily_report", "* * * * *", "UTC", enabled=False)
    now = datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC)

    assert sleep_seconds([disabled], now) == POLL_INTERVAL_SECONDS


def test_sleep_ignores_an_unreadable_row() -> None:
    corrupt = JobSchedule("hourly_chain", "99 * * * *", "UTC", enabled=True)
    now = datetime(2026, 5, 14, 12, 0, 1, tzinfo=UTC)

    assert sleep_seconds([corrupt], now) == POLL_INTERVAL_SECONDS


def test_sleep_never_returns_zero() -> None:
    # One microsecond before the slot; a zero sleep would spin on the database.
    tight = JobSchedule("hourly_chain", "0 */6 * * *", "UTC", enabled=True)
    now = datetime(2026, 5, 14, 17, 59, 59, 999_999, tzinfo=UTC)

    assert sleep_seconds([tight], now) == MIN_SLEEP_SECONDS


def test_sleep_with_no_schedules_is_the_poll_interval() -> None:
    assert sleep_seconds([], datetime(2026, 5, 14, 12, 0, tzinfo=UTC)) == POLL_INTERVAL_SECONDS


async def test_due_job_is_dispatched_by_name() -> None:
    chain = AsyncMock()
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.record_run", AsyncMock()),
    ):
        await run_due_jobs([ALWAYS_DUE], datetime.now(UTC))

    chain.assert_awaited_once()


async def test_slot_is_claimed_before_the_job_runs() -> None:
    # The stamp goes in first: a job that runs for an hour must not be started
    # again by the next poll.
    claimed = AsyncMock()
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": AsyncMock()}),
        patch("src.scheduler.main.record_run", claimed),
    ):
        await run_due_jobs([ALWAYS_DUE], datetime.now(UTC))

    claimed.assert_awaited_once()
    job_name, fire_at = claimed.await_args.args
    assert job_name == "hourly_chain"
    assert datetime.now(UTC) - fire_at < timedelta(seconds=MISSED_TICK_GRACE_SECONDS)


async def test_job_that_is_not_due_does_not_run() -> None:
    chain = AsyncMock()
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.record_run", AsyncMock()),
    ):
        await run_due_jobs([NEVER_DUE], datetime.now(UTC))

    chain.assert_not_awaited()


async def test_disabled_row_does_not_run() -> None:
    chain = AsyncMock()
    disabled = JobSchedule("hourly_chain", "* * * * *", "UTC", enabled=False)
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.record_run", AsyncMock()),
    ):
        await run_due_jobs([disabled], datetime.now(UTC))

    chain.assert_not_awaited()


async def test_job_without_a_handler_is_skipped_quietly() -> None:
    # `daily_report` is seeded before its handler exists (slice 02).
    pending = JobSchedule("daily_report", "* * * * *", "UTC", enabled=True)
    with patch("src.scheduler.main.record_run", AsyncMock()):
        await run_due_jobs([pending], datetime.now(UTC))  # must not raise


async def test_unreadable_row_does_not_stop_the_other_jobs() -> None:
    chain = AsyncMock()
    corrupt = JobSchedule("daily_report", "99 * * * *", "UTC", enabled=True)
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.record_run", AsyncMock()),
    ):
        await run_due_jobs([corrupt, ALWAYS_DUE], datetime.now(UTC))

    chain.assert_awaited_once()


async def test_failing_job_does_not_escape() -> None:
    chain = AsyncMock(side_effect=RuntimeError("boom"))
    with (
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.record_run", AsyncMock()),
    ):
        await run_due_jobs([ALWAYS_DUE], datetime.now(UTC))  # must not raise

    chain.assert_awaited_once()


def _sleep_once_then_stop(recorded: list[float]) -> object:
    """A fake `asyncio.sleep` that ends the loop after one iteration."""

    async def fake_sleep(seconds: float) -> None:
        recorded.append(seconds)
        raise asyncio.CancelledError

    return fake_sleep


async def test_loop_reads_the_schedules_and_runs_what_is_due() -> None:
    sleeps: list[float] = []
    chain = AsyncMock()
    with (
        patch("src.scheduler.main.load_schedules", AsyncMock(return_value=[ALWAYS_DUE])),
        patch("src.scheduler.main.record_run", AsyncMock()),
        patch.dict(JOB_HANDLERS, {"hourly_chain": chain}),
        patch("src.scheduler.main.asyncio.sleep", _sleep_once_then_stop(sleeps)),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_scheduler()

    chain.assert_awaited_once()
    assert len(sleeps) == 1
    assert MIN_SLEEP_SECONDS <= sleeps[0] <= POLL_INTERVAL_SECONDS


async def test_loop_rereads_the_table_every_iteration() -> None:
    # This is what lets a UI edit land without restarting the container.
    sleeps: list[float] = []
    loader = AsyncMock(return_value=[NEVER_DUE])
    with (
        patch("src.scheduler.main.load_schedules", loader),
        patch("src.scheduler.main.asyncio.sleep", _sleep_once_then_stop(sleeps)),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_scheduler()

    loader.assert_awaited_once()
    assert sleeps == [POLL_INTERVAL_SECONDS]


async def test_loop_survives_an_unreadable_database() -> None:
    sleeps: list[float] = []
    with (
        patch("src.scheduler.main.load_schedules", AsyncMock(side_effect=OSError("db down"))),
        patch("src.scheduler.main.asyncio.sleep", _sleep_once_then_stop(sleeps)),
        pytest.raises(asyncio.CancelledError),
    ):
        await run_scheduler()

    # It sleeps a poll and tries again instead of exiting the process.
    assert sleeps == [POLL_INTERVAL_SECONDS]
