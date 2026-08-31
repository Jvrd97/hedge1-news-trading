# [review:need-review] selfreview-05
# summary: the system_reports table — one row per reported period, metrics as
# JSONB, narrative NULL when the model did not answer.
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, Numeric, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

# Widths for the report row. `report_type` holds a short tag ("daily" /
# "weekly"); the column is deliberately not an enum, so adding a period shape
# is a code change rather than a type migration.
REPORT_TYPE_MAX_LENGTH = 16

REPORT_TYPE_DAILY = "daily"
REPORT_TYPE_WEEKLY = "weekly"
REPORT_TYPES: tuple[str, ...] = (REPORT_TYPE_DAILY, REPORT_TYPE_WEEKLY)


class SystemReport(Base):
    """What the system did over one period.

    The period is half-open — `[period_start, period_end)` — which is what
    makes two consecutive daily reports cover every row exactly once.

    Nothing here is unique: the same window may be collected by hand more than
    once, and comparing two collections of the same period is a legitimate way
    to check that the metrics are deterministic.
    """

    __tablename__ = "system_reports"
    __table_args__ = (
        # The list page is "newest first"; the detail page is by id.
        Index("ix_system_reports_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(
        String(REPORT_TYPE_MAX_LENGTH), nullable=False
    )
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    # Written by the narrator pass over `metrics`; NULL means the model was
    # asked and did not answer, which the UI renders as "not assembled".
    narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    # What producing this report cost: the narrator's single call. Zero when
    # no narrative was assembled — a failed call is not billed.
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(10, 6), nullable=False, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
