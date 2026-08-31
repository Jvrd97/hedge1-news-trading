# [review:need-review] selfreview-02
# summary: report assembly — period to metrics to one stored row — plus the
# daily_report job handler and the window a scheduled run covers.
"""Assembling a report.

The whole job is three steps: take a period, compute the metrics, store one
row. Two things are worth stating out loud.

A quiet period is not an error. A window in which nothing ran produces a
report of zeros with `has_data: false` — "nothing happened" is an answer the
operator needs, and a scheduled job that raised instead would leave a gap in
the history exactly on the days worth noticing.

A scheduled daily run reports on the 24 hours behind its fire time, not on a
calendar day. The job fires in the evening; a calendar day would leave the
hours between the fire time and midnight out of every report, and the trailing
window makes consecutive runs join edge to edge with no gap and no overlap.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from src.reports import repo
from src.reports.metrics import collect_metrics
from src.reports.models import REPORT_TYPE_DAILY, REPORT_TYPES
from src.reports.repo import StoredReport
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)

# How far back a scheduled daily report looks from its fire time.
DAILY_REPORT_WINDOW_HOURS = 24


class InvalidPeriodError(ValueError):
    """A period that cannot be reported on — empty, inverted, or a bad type."""


def daily_window(now: datetime) -> tuple[datetime, datetime]:
    """The window a daily run fired at `now` covers: `[now - 24h, now)`."""
    return now - timedelta(hours=DAILY_REPORT_WINDOW_HOURS), now


async def build_report(
    session: AsyncSession,
    *,
    report_type: str,
    period_start: datetime,
    period_end: datetime,
) -> StoredReport:
    """Compute the metrics for a period and store them as one report.

    Raises `InvalidPeriodError` before touching the database when the period
    is not a forward-running window or the type is not one we know.
    """
    if report_type not in REPORT_TYPES:
        raise InvalidPeriodError(f"unknown report type: {report_type!r}")
    if period_end <= period_start:
        raise InvalidPeriodError("period_end must be after period_start")

    metrics = await collect_metrics(
        session, period_start=period_start, period_end=period_end
    )
    return await repo.insert_report(
        session,
        report_type=report_type,
        period_start=period_start,
        period_end=period_end,
        metrics=metrics.as_dict(),
    )


async def run_daily_report(now: datetime | None = None) -> None:
    """Scheduler handler for the `daily_report` job.

    Opens its own session — the scheduler has no request to borrow one from —
    and reports on the window ending at the moment it fired.
    """
    fired_at = now or datetime.now(UTC)
    period_start, period_end = daily_window(fired_at)
    session_factory = get_sessionmaker()
    async with session_factory() as session:
        report = await build_report(
            session,
            report_type=REPORT_TYPE_DAILY,
            period_start=period_start,
            period_end=period_end,
        )
    logger.info(
        "daily_report_built",
        extra={
            "report_id": report.id,
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
        },
    )
