# [review:need-review] selfreview-01
# summary: unit tests for the schedule domain — next run in a local zone across
# both DST sides, validation errors, disabled rows, and the no-catch-up window.
"""Unit: `src/scheduler/schedules.py`. Pure time math, zero I/O.

The schedule is the only place that knows what a cron expression and a time
zone mean, so this is where DST correctness and the missed-tick policy of
ADR-0021 are pinned down. croniter and zoneinfo are the real ones — only
"now" is supplied by the test.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from src.scheduler.schedules import (
    MISSED_TICK_GRACE_SECONDS,
    InvalidScheduleError,
    JobSchedule,
    due_fire_at,
    next_run_at,
    validate,
)

HOURLY = JobSchedule(
    job_name="hourly_chain",
    cron_expr="0 */6 * * *",
    timezone="UTC",
    enabled=True,
)
BERLIN_EVENING = JobSchedule(
    job_name="daily_report",
    cron_expr="0 20 * * *",
    timezone="Europe/Berlin",
    enabled=True,
)


def test_next_run_at_utc_matches_the_six_hour_cadence() -> None:
    now = datetime(2026, 5, 14, 14, 30, tzinfo=UTC)
    assert next_run_at(HOURLY, now) == datetime(2026, 5, 14, 18, 0, tzinfo=UTC)


def test_next_run_at_is_strictly_future_on_a_slot() -> None:
    # Exactly on a slot the answer is the *next* slot; otherwise a tick that
    # finished within the same second would immediately re-fire.
    now = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    assert next_run_at(HOURLY, now) == datetime(2026, 5, 14, 18, 0, tzinfo=UTC)


def test_next_run_at_in_summer_time_is_18_utc() -> None:
    # CEST (UTC+2): 20:00 Berlin == 18:00 UTC.
    now = datetime(2026, 7, 15, 10, 0, tzinfo=UTC)
    assert next_run_at(BERLIN_EVENING, now) == datetime(2026, 7, 15, 18, 0, tzinfo=UTC)


def test_next_run_at_in_winter_time_is_19_utc() -> None:
    # CET (UTC+1): the same local 20:00 is one hour later in UTC.
    now = datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
    assert next_run_at(BERLIN_EVENING, now) == datetime(2026, 1, 15, 19, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # Spring forward (2026-03-29): the clock jumps 02:00 -> 03:00 CEST.
        (datetime(2026, 3, 29, 0, 0, tzinfo=UTC), datetime(2026, 3, 29, 18, 0, tzinfo=UTC)),
        # Fall back (2026-10-25): the clock repeats 02:00 -> 03:00 CET.
        (datetime(2026, 10, 25, 0, 0, tzinfo=UTC), datetime(2026, 10, 25, 19, 0, tzinfo=UTC)),
    ],
)
def test_next_run_at_holds_local_20_00_across_the_dst_switch(
    now: datetime, expected: datetime
) -> None:
    assert next_run_at(BERLIN_EVENING, now) == expected


def test_next_run_at_returns_none_when_disabled() -> None:
    disabled = JobSchedule("daily_report", "0 20 * * *", "Europe/Berlin", enabled=False)
    assert next_run_at(disabled, datetime(2026, 7, 15, 10, 0, tzinfo=UTC)) is None


def test_next_run_at_is_returned_in_utc_whatever_the_zone() -> None:
    result = next_run_at(BERLIN_EVENING, datetime(2026, 7, 15, 10, 0, tzinfo=UTC))
    assert result is not None
    assert result.utcoffset() == timedelta(0)


def test_invalid_cron_expression_is_rejected() -> None:
    with pytest.raises(InvalidScheduleError, match="cron"):
        validate("99 * * * *", "UTC")


def test_cron_expression_with_wrong_column_count_is_rejected() -> None:
    with pytest.raises(InvalidScheduleError, match="cron"):
        validate("0 20 * *", "UTC")


def test_unknown_timezone_is_rejected() -> None:
    with pytest.raises(InvalidScheduleError, match="time zone"):
        validate("0 20 * * *", "Mars/Olympus_Mons")


def test_valid_pair_passes_validation() -> None:
    validate("0 */6 * * *", "Europe/Berlin")


def test_next_run_at_raises_on_a_corrupt_row() -> None:
    corrupt = JobSchedule("hourly_chain", "99 * * * *", "UTC", enabled=True)
    with pytest.raises(InvalidScheduleError):
        next_run_at(corrupt, datetime(2026, 5, 14, 14, 30, tzinfo=UTC))


def test_due_fire_at_returns_the_slot_just_passed() -> None:
    fire = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    now = fire + timedelta(seconds=1)
    assert due_fire_at(HOURLY, now) == fire


def test_due_fire_at_is_none_before_the_slot() -> None:
    # One second early the previous slot is six hours old — outside the grace
    # window, so nothing is due yet.
    now = datetime(2026, 5, 14, 11, 59, 59, tzinfo=UTC)
    assert due_fire_at(HOURLY, now) is None


def test_due_fire_at_skips_a_tick_missed_by_more_than_the_grace_window() -> None:
    # ADR-0021 missed-tick policy: skip, never catch up.
    fire = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    now = fire + timedelta(seconds=MISSED_TICK_GRACE_SECONDS + 1)
    assert due_fire_at(HOURLY, now) is None


def test_due_fire_at_is_none_when_the_slot_was_already_run() -> None:
    fire = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    already_ran = JobSchedule(
        "hourly_chain", "0 */6 * * *", "UTC", enabled=True, last_run_at=fire
    )
    assert due_fire_at(already_ran, fire + timedelta(seconds=1)) is None


def test_due_fire_at_fires_a_slot_newer_than_the_last_run() -> None:
    previous = datetime(2026, 5, 14, 6, 0, tzinfo=UTC)
    fire = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    schedule = JobSchedule(
        "hourly_chain", "0 */6 * * *", "UTC", enabled=True, last_run_at=previous
    )
    assert due_fire_at(schedule, fire + timedelta(seconds=1)) == fire


def test_due_fire_at_is_none_when_disabled() -> None:
    fire = datetime(2026, 5, 14, 12, 0, tzinfo=UTC)
    disabled = JobSchedule("hourly_chain", "0 */6 * * *", "UTC", enabled=False)
    assert due_fire_at(disabled, fire + timedelta(seconds=1)) is None


def test_due_fire_at_uses_the_local_zone() -> None:
    # 20:00 CEST == 18:00 UTC; a second later that slot is due.
    fire = datetime(2026, 7, 15, 18, 0, tzinfo=UTC)
    assert due_fire_at(BERLIN_EVENING, fire + timedelta(seconds=1)) == fire
