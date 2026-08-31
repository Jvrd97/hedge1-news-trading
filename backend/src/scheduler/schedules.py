# [review:need-review] selfreview-01
# summary: the schedule as a domain concept — cron/zone validation, next run in
# a local zone across DST, and the no-catch-up due window of ADR-0021.
"""What a job schedule means, independent of where it is stored.

A schedule is a cron expression read in a named time zone. Keeping the zone
next to the expression is what makes "20:00 Berlin" hold across the March and
October switches: croniter walks the local clock, and only the answer is
converted back to UTC.

Two questions are asked of a schedule:

* `next_run_at` — when will this fire next? Used for the sleep interval and
  for the "next run" the settings UI shows.
* `due_fire_at` — did a slot just pass that we still owe a run for? A slot
  older than `MISSED_TICK_GRACE_SECONDS` is dropped rather than caught up,
  which is the missed-tick policy of ADR-0021.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter

# How stale a passed slot may be and still fire. It has to exceed the
# scheduler's poll interval — otherwise a tick that lands between two polls
# would be dropped — while staying far below the tightest cadence we schedule,
# so a genuinely missed tick is never resurrected hours later.
MISSED_TICK_GRACE_SECONDS = 90.0


class InvalidScheduleError(ValueError):
    """A cron expression or time zone that cannot be turned into firing times."""


@dataclass(frozen=True, slots=True)
class JobSchedule:
    """One named job and when it should run.

    `last_run_at` is the slot the job last fired for, not the moment the run
    finished: it is what stops a single slot from firing twice.
    """

    job_name: str
    cron_expr: str
    timezone: str
    enabled: bool
    last_run_at: datetime | None = None


def validate(cron_expr: str, timezone: str) -> None:
    """Raise `InvalidScheduleError` unless both parts are usable.

    Called before anything is written, so a stored row always produces firing
    times and the scheduler loop never has to reason about garbage.
    """
    if not croniter.is_valid(cron_expr):
        raise InvalidScheduleError(f"invalid cron expression: {cron_expr!r}")
    _resolve_zone(timezone)


def next_run_at(schedule: JobSchedule, now: datetime) -> datetime | None:
    """First firing strictly after `now`, in UTC. `None` when disabled."""
    if not schedule.enabled:
        return None
    local_next: datetime = _cron(schedule, now).get_next(datetime)
    return local_next.astimezone(UTC)


def due_fire_at(
    schedule: JobSchedule,
    now: datetime,
    *,
    grace_seconds: float = MISSED_TICK_GRACE_SECONDS,
) -> datetime | None:
    """The slot this job owes a run for, or `None` when nothing is due.

    A slot is owed when it has already passed, is younger than `grace_seconds`,
    and is newer than the last slot the job ran for.
    """
    if not schedule.enabled:
        return None
    local_previous: datetime = _cron(schedule, now).get_prev(datetime)
    fire_at = local_previous.astimezone(UTC)
    if (now - fire_at).total_seconds() > grace_seconds:
        return None
    if schedule.last_run_at is not None and schedule.last_run_at >= fire_at:
        return None
    return fire_at


def _cron(schedule: JobSchedule, now: datetime) -> croniter:
    """A croniter anchored at `now` as read on the schedule's local clock."""
    if not croniter.is_valid(schedule.cron_expr):
        raise InvalidScheduleError(f"invalid cron expression: {schedule.cron_expr!r}")
    return croniter(schedule.cron_expr, now.astimezone(_resolve_zone(schedule.timezone)))


def _resolve_zone(timezone: str) -> ZoneInfo:
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise InvalidScheduleError(f"unknown time zone: {timezone!r}") from exc
