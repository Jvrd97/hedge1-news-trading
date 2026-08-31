# [review:need-review] selfreview-02
# summary: the scheduler loop reads job_schedules from the database every
# iteration; daily_report now resolves to the report builder.
"""hedge1-scheduler — the third entrypoint (ADR-0021, ADR-0025).

A timing-only croniter + asyncio loop. It owns no business logic and no
locking — the Postgres advisory lock and all trading I/O live inside the job
handlers. Run as `python -m src.scheduler.main`.

The cadence comes from the `job_schedules` table, not from a constant
(ADR-0025). The table is re-read every iteration and the sleep is capped at
`POLL_INTERVAL_SECONDS`, so an edit made in the settings UI takes effect
within one poll and never needs a container restart.

Missed-tick policy (ADR-0021): skip and wait for the next slot. We do not
catch up — `schedules.due_fire_at` drops any slot older than its grace window.
Replicas are capped at 1 in docker-compose; the advisory lock is the
defense-in-depth if that is ever violated.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from src.orchestrator.services import run_hourly_chain
from src.reports.services import run_daily_report
from src.scheduler.schedules import InvalidScheduleError, JobSchedule, due_fire_at, next_run_at
from src.settings import repo
from src.shared.db.session import get_sessionmaker
from src.shared.logging import configure_logging

logger = logging.getLogger(__name__)

# Longest the loop will sleep, however far away the next slot is. This is the
# worst-case delay between saving a schedule in the UI and the loop honouring
# it, and it must stay below `schedules.MISSED_TICK_GRACE_SECONDS` so a slot
# landing between two polls is still recognised as due.
POLL_INTERVAL_SECONDS = 30.0

# Floor on the sleep. `asyncio.sleep` can return a hair early, which would put
# the loop just before the slot it is waiting for; without a floor those near
# misses would re-read the database in a tight spin.
MIN_SLEEP_SECONDS = 0.5

JobHandler = Callable[[], Awaitable[None]]

# What each `job_name` in `job_schedules` actually runs. A row whose name is
# missing here is inert: `weekly_report` is still seeded disabled and gets its
# handler in a later slice.
JOB_HANDLERS: dict[str, JobHandler] = {
    "hourly_chain": run_hourly_chain,
    "daily_report": run_daily_report,
}


async def load_schedules() -> list[JobSchedule]:
    """Every schedule as currently stored. Own session, released immediately."""
    session_factory = get_sessionmaker()
    async with session_factory() as session:
        return await repo.list_schedules(session)


async def record_run(job_name: str, fire_at: datetime) -> None:
    """Claim a slot for a job before running it, so it cannot fire twice."""
    session_factory = get_sessionmaker()
    async with session_factory() as session:
        await repo.record_run(session, job_name, fire_at)


def sleep_seconds(schedules: list[JobSchedule], now: datetime) -> float:
    """How long to sleep: until the earliest next run, capped at the poll.

    A schedule that cannot be read is ignored rather than fatal — the loop
    still has to serve the jobs whose rows are fine.
    """
    soonest = POLL_INTERVAL_SECONDS
    for schedule in schedules:
        try:
            upcoming = next_run_at(schedule, now)
        except InvalidScheduleError:
            continue
        if upcoming is None:
            continue
        soonest = min(soonest, (upcoming - now).total_seconds())
    return max(soonest, MIN_SLEEP_SECONDS)


async def run_due_jobs(schedules: list[JobSchedule], now: datetime) -> None:
    """Run every job whose slot has just passed and is still unclaimed."""
    for schedule in schedules:
        try:
            fire_at = due_fire_at(schedule, now)
        except InvalidScheduleError:
            logger.exception("schedule_unreadable", extra={"job_name": schedule.job_name})
            continue
        if fire_at is None:
            continue
        await record_run(schedule.job_name, fire_at)
        await _run_job(schedule.job_name, fire_at)


async def _run_job(job_name: str, fire_at: datetime) -> None:
    """Run one job's handler.

    A failure is logged and swallowed — one bad tick must never kill the
    scheduler loop. Each handler isolates its own per-item failures; this
    guard catches whatever escapes them (e.g. a DB outage).
    """
    handler = JOB_HANDLERS.get(job_name)
    if handler is None:
        logger.warning("job_has_no_handler", extra={"job_name": job_name})
        return

    logger.info("tick_started", extra={"job_name": job_name, "fire_at": fire_at.isoformat()})
    try:
        await handler()
        logger.info("tick_finished", extra={"job_name": job_name})
    except Exception:
        logger.exception("job_failed", extra={"job_name": job_name})


async def run_scheduler() -> None:
    """Re-read the schedules, run what is due, sleep, repeat forever."""
    logger.info("scheduler_started", extra={"poll_interval_seconds": POLL_INTERVAL_SECONDS})
    while True:
        try:
            schedules = await load_schedules()
        except Exception:
            # A database blip must not end the loop; retry on the next poll.
            logger.exception("schedules_unreadable")
            schedules = []

        await run_due_jobs(schedules, datetime.now(UTC))
        await asyncio.sleep(sleep_seconds(schedules, datetime.now(UTC)))


def main() -> None:
    configure_logging()
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
