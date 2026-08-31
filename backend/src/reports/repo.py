# [review:need-review] selfreview-05
# summary: persistence for system_reports — insert one report, attach the
# narrative and its price, list newest first, fetch one by id.
"""Persistence for stored reports.

Every function returns `StoredReport`, a plain frozen record. The ORM row
stays here: an `AssetSynthesis`-style lazy attribute reaching the API layer
would turn a detached-instance error into a 500 at the worst moment.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.reports.models import SystemReport

# Page size ceiling for the list endpoint — the UI shows a short history and
# an unbounded LIMIT is how a JSONB-heavy table becomes a slow page.
MAX_LIST_LIMIT = 200


@dataclass(frozen=True, slots=True)
class StoredReport:
    """One `system_reports` row, detached from the session."""

    id: int
    report_type: str
    period_start: datetime
    period_end: datetime
    metrics: dict[str, Any]
    narrative: str | None
    cost_usd: Decimal
    created_at: datetime


async def insert_report(
    session: AsyncSession,
    *,
    report_type: str,
    period_start: datetime,
    period_end: datetime,
    metrics: dict[str, Any],
    cost_usd: Decimal = Decimal("0"),
) -> StoredReport:
    """Write one report and return it as stored, id and timestamp included."""
    row = SystemReport(
        report_type=report_type,
        period_start=period_start,
        period_end=period_end,
        metrics=metrics,
        narrative=None,
        cost_usd=cost_usd,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _to_stored(row)


async def attach_narrative(
    session: AsyncSession,
    report_id: int,
    *,
    narrative: str,
    cost_usd: Decimal,
) -> StoredReport:
    """Write the narrative and what it cost onto an already stored report.

    A second write rather than a wider INSERT: the metrics are the expensive
    part and are committed before the LLM is called, so a provider that never
    answers leaves a report with numbers instead of no report at all.
    """
    row = await session.get(SystemReport, report_id)
    if row is None:
        raise LookupError(f"unknown report: {report_id}")
    row.narrative = narrative
    row.cost_usd = cost_usd
    await session.commit()
    await session.refresh(row)
    return _to_stored(row)


async def list_reports(
    session: AsyncSession, *, limit: int = 50, offset: int = 0
) -> list[StoredReport]:
    """Reports newest first. `limit` is clamped to `MAX_LIST_LIMIT`."""
    rows = (
        await session.execute(
            select(SystemReport)
            .order_by(SystemReport.created_at.desc(), SystemReport.id.desc())
            .limit(min(limit, MAX_LIST_LIMIT))
            .offset(offset)
        )
    ).scalars()
    return [_to_stored(row) for row in rows]


async def get_report(session: AsyncSession, report_id: int) -> StoredReport | None:
    """One report, or `None` when no such id exists."""
    row = await session.get(SystemReport, report_id)
    return None if row is None else _to_stored(row)


def _to_stored(row: SystemReport) -> StoredReport:
    return StoredReport(
        id=row.id,
        report_type=row.report_type,
        period_start=row.period_start,
        period_end=row.period_end,
        metrics=row.metrics,
        narrative=row.narrative,
        cost_usd=row.cost_usd,
        created_at=row.created_at,
    )
