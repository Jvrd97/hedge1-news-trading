"""hedge1-scheduler — the third entrypoint (ADR-0021).

A timing-only croniter + asyncio loop that invokes
`orchestrator.run_hourly_chain` at the top of every hour. It owns no business
logic, no DB sessions, and no locking — the Postgres advisory lock and all I/O
live inside `run_hourly_chain`. Run as `python -m src.scheduler.main`.

Missed-tick policy (ADR-0021): skip and wait for the next tick. We do not
catch up. Replicas are capped at 1 in docker-compose; the advisory lock is the
defense-in-depth if that is ever violated.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime

from croniter import croniter

from src.orchestrator.services import run_hourly_chain
from src.shared.logging import configure_logging

logger = logging.getLogger(__name__)

# Every 6 hours UTC-aligned at 00/06/12/18 (consilium-01). ADR-0021: the
# schedule lives in code, not in config or DB.
CRON_EXPR = "0 */6 * * *"


def seconds_until_next_tick(now: datetime) -> float:
    """Wall-clock seconds from `now` until the next cron firing.

    Recomputed every iteration so the loop tracks the wall clock instead of
    drifting the way a fixed `asyncio.sleep(3600)` would. `get_next` is
    strictly future, so calling exactly on the hour returns the *next* hour.
    """
    next_run: datetime = croniter(CRON_EXPR, now).get_next(datetime)
    return (next_run - now).total_seconds()


async def _run_tick() -> None:
    """Run one hourly chain.

    A failure is logged and swallowed — one bad tick must never kill the
    scheduler loop. The chain itself isolates per-signal failures; this guard
    catches anything that escapes it (e.g. a DB outage).
    """
    logger.info("tick_started")
    try:
        await run_hourly_chain()
        logger.info("tick_finished")
    except Exception:
        logger.exception("hourly_chain_failed")


async def run_scheduler() -> None:
    """Sleep until the next tick, run it, repeat forever."""
    logger.info(
        "scheduler_started",
        extra={
            "cron_expr": CRON_EXPR,
            "next_tick_seconds": seconds_until_next_tick(datetime.now(UTC)),
        },
    )
    while True:
        sleep_for = seconds_until_next_tick(datetime.now(UTC))
        if sleep_for > 0:
            await asyncio.sleep(sleep_for)
        await _run_tick()


def main() -> None:
    configure_logging()
    asyncio.run(run_scheduler())


if __name__ == "__main__":
    main()
