# [review:need-review] chat-memory
# summary: /api/reports — list the stored reports, open one, collect one by
# hand over an arbitrary window; latest_report for other modules (chat).
"""FastAPI router for the reports tab.

Three endpoints. The list is a header row per report — the metrics blob stays
out of it, so opening the tab does not pull every JSONB payload the system has
ever written. The detail carries the metrics. Collection takes an explicit
window rather than a named preset ("yesterday", "last 7 days"): the presets
are a UI convenience computed in the operator's own browser time zone, and the
backend stays with one unambiguous contract.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from src.reports import repo, services
from src.reports.repo import MAX_LIST_LIMIT, StoredReport
from src.shared.db.session import get_session

ReportType = Literal["daily", "weekly"]

DEFAULT_LIST_LIMIT = 50


class ReportSummaryDTO(BaseModel):
    """One row of the reports list — everything but the metrics blob."""

    id: int
    report_type: str
    period_start: datetime
    period_end: datetime
    has_narrative: bool
    cost_usd: Decimal
    created_at: datetime

    @classmethod
    def from_stored(cls, report: StoredReport) -> ReportSummaryDTO:
        return cls(
            id=report.id,
            report_type=report.report_type,
            period_start=report.period_start,
            period_end=report.period_end,
            has_narrative=report.narrative is not None,
            cost_usd=report.cost_usd,
            created_at=report.created_at,
        )


class ReportDTO(BaseModel):
    """One full report. `metrics` is passed through as stored."""

    id: int
    report_type: str
    period_start: datetime
    period_end: datetime
    metrics: dict[str, Any]
    narrative: str | None
    cost_usd: Decimal
    created_at: datetime

    @classmethod
    def from_stored(cls, report: StoredReport) -> ReportDTO:
        return cls(
            id=report.id,
            report_type=report.report_type,
            period_start=report.period_start,
            period_end=report.period_end,
            metrics=report.metrics,
            narrative=report.narrative,
            cost_usd=report.cost_usd,
            created_at=report.created_at,
        )


class CollectReportDTO(BaseModel):
    """A manual collection request: which shape, over which window.

    Both bounds must carry an offset. The stored timestamps are `timestamptz`;
    a naive bound would be silently read as the database's zone and quietly
    report on the wrong hours.
    """

    report_type: ReportType
    period_start: datetime
    period_end: datetime

    @field_validator("period_start", "period_end")
    @classmethod
    def _require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("period bounds must carry a UTC offset")
        return value


async def latest_report(session: AsyncSession) -> ReportDTO | None:
    """The newest stored report, or None. Cross-module entry point (ADR-0003)."""
    newest = await repo.list_reports(session, limit=1)
    return ReportDTO.from_stored(newest[0]) if newest else None


router = APIRouter(tags=["reports"], prefix="/reports")


@router.get("", response_model=list[ReportSummaryDTO])
async def read_reports(
    limit: int = Query(DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[ReportSummaryDTO]:
    """Stored reports, newest first."""
    stored = await repo.list_reports(session, limit=limit, offset=offset)
    return [ReportSummaryDTO.from_stored(report) for report in stored]


@router.get("/{report_id}", response_model=ReportDTO)
async def read_report(
    report_id: int,
    session: AsyncSession = Depends(get_session),
) -> ReportDTO:
    """One report with its metrics."""
    report = await repo.get_report(session, report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown report: {report_id}"
        )
    return ReportDTO.from_stored(report)


@router.post(
    "/collect", response_model=ReportDTO, status_code=status.HTTP_201_CREATED
)
async def collect_report(
    payload: CollectReportDTO,
    session: AsyncSession = Depends(get_session),
) -> ReportDTO:
    """Collect a report over an arbitrary window, right now."""
    try:
        report = await services.build_report(
            session,
            report_type=payload.report_type,
            period_start=payload.period_start,
            period_end=payload.period_end,
        )
    except services.InvalidPeriodError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return ReportDTO.from_stored(report)
