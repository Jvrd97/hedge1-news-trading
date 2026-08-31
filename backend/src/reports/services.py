# [review:need-review] selfreview-05
# summary: report assembly — period to metrics to one stored row, then the LLM
# pass that writes the narrative over those metrics without ever risking them.
"""Assembling a report.

The job is four steps: take a period, compute the metrics, store one row, and
ask a model to read the numbers back as prose. Three things are worth stating
out loud.

A quiet period is not an error. A window in which nothing ran produces a
report of zeros with `has_data: false` — "nothing happened" is an answer the
operator needs, and a scheduled job that raised instead would leave a gap in
the history exactly on the days worth noticing.

A scheduled daily run reports on the 24 hours behind its fire time, not on a
calendar day. The job fires in the evening; a calendar day would leave the
hours between the fire time and midnight out of every report, and the trailing
window makes consecutive runs join edge to edge with no gap and no overlap.

The narrative cannot cost the report. The metrics are nine SQL groups over a
period and they are committed before the model is called; a provider that
refuses, times out or is not configured at all leaves the numbers stored and
`narrative` NULL, which the list and the detail both render as "not
assembled". Text is the part of a report the operator can do without.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import complete_text
from src.reports import repo
from src.reports.metrics import collect_metrics
from src.reports.models import REPORT_TYPE_DAILY, REPORT_TYPES
from src.reports.narrator import LLMNarrator, Narrator
from src.reports.repo import StoredReport
from src.settings.defaults import report_defaults
from src.settings.repo import load_report
from src.shared.config import get_settings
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
    narrator: Narrator | None = None,
) -> StoredReport:
    """Compute the metrics for a period, store them, and narrate them.

    `narrator` defaults to the model named in the settings row, so a saved
    change applies to the next report with no redeploy. Passing one explicitly
    is how a test keeps a provider out of the path.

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
    report = await repo.insert_report(
        session,
        report_type=report_type,
        period_start=period_start,
        period_end=period_end,
        metrics=metrics.as_dict(),
    )
    return await _narrate(session, report, narrator)


async def configured_narrator(session: AsyncSession) -> Narrator:
    """The narrator the next report will use: stored model, env as its default."""
    config = await load_report(session, defaults=report_defaults(get_settings()))
    return LLMNarrator(complete_text, model=config.narrator_model)


async def _narrate(
    session: AsyncSession, report: StoredReport, narrator: Narrator | None
) -> StoredReport:
    """Attach a narrative to a stored report, or leave it unassembled.

    Every failure path ends the same way — the report as it already is. The
    `LLMNarrator` contract says a provider failure comes back as `None`, and
    the broad catch covers the rest: reading the settings row, and any
    narrator that breaks that contract by raising. Nothing here is worth
    losing metrics that are already on disk over.
    """
    try:
        resolved = narrator if narrator is not None else await configured_narrator(session)
        narrative = await resolved.narrate(report.metrics)
    except Exception:
        logger.warning(
            "report_narrative_failed report_id=%s", report.id, exc_info=True
        )
        return report
    if narrative is None:
        logger.warning("report_narrative_unassembled report_id=%s", report.id)
        return report
    return await repo.attach_narrative(
        session,
        report.id,
        narrative=narrative.text,
        cost_usd=narrative.cost_usd,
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
            "has_narrative": report.narrative is not None,
        },
    )
