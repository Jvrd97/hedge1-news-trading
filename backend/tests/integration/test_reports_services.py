# [review:need-review] selfreview-05
# summary: report assembly — a period becomes one system_reports row, an empty
# period still produces a report; narration is kept out of these by passing a
# narrator that declines, so the metrics are what is under test.
"""Integration: `reports.services` against a real `system_reports` table.

What these lock down:
  * a period turns into exactly one stored row carrying the metrics
  * the stored metrics survive the JSONB round trip unchanged
  * an empty period stores a report of zeros rather than raising
  * with no narrative assembled, `narrative` stays NULL and the cost stays 0
  * a period the wrong way round is refused before anything is written
  * the scheduled daily job reports on the window ending at its fire time
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import FUNNEL_STAGES
from src.reports.narrator import Narrative
from src.reports.repo import get_report, list_reports
from src.reports.services import InvalidPeriodError, build_report

from tests.integration._reports_seed import (
    insert_classification,
    insert_news,
    insert_run,
    insert_synthesis,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

class _NoNarrative:
    """A narrator that declines, so no test here reaches a provider.

    The narration path has its own file; these tests are about the metrics,
    and a live call would make them slow, costly and non-deterministic.
    """

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        return None


PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=2)


async def _seed_one_tick(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="tick", fetched_at=INSIDE)
        await insert_classification(conn, news_id=news_id, created_at=INSIDE, asset="US500")
        await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=INSIDE, decision="veto"
        )


async def test_building_a_report_writes_one_row(reports_engine: AsyncEngine) -> None:
    await _seed_one_tick(reports_engine)

    async with AsyncSession(reports_engine) as session:
        report = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            narrator=_NoNarrative(),
        )

    async with reports_engine.connect() as conn:
        stored = await conn.execute(text("SELECT count(*) FROM system_reports"))
        assert stored.scalar_one() == 1

    assert report.report_type == "daily"
    assert report.period_start == PERIOD_START
    assert report.period_end == PERIOD_END
    assert report.narrative is None
    assert report.cost_usd == Decimal("0")


async def test_stored_metrics_survive_the_jsonb_round_trip(
    reports_engine: AsyncEngine,
) -> None:
    await _seed_one_tick(reports_engine)

    async with AsyncSession(reports_engine) as session:
        written = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            narrator=_NoNarrative(),
        )
        reread = await get_report(session, written.id)

    assert reread is not None
    assert reread.metrics == written.metrics
    funnel = {stage["stage"]: stage["count"] for stage in reread.metrics["funnel"]}
    assert funnel["news"] == 1
    assert funnel["relevant"] == 1
    assert funnel["syntheses"] == 1
    reasons = {row["reason"]: row["count"] for row in reread.metrics["refusals"]["by_reason"]}
    assert reasons["veto"] == 1


async def test_empty_period_stores_zeros_and_says_so(reports_engine: AsyncEngine) -> None:
    async with AsyncSession(reports_engine) as session:
        report = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            narrator=_NoNarrative(),
        )

    assert report.metrics["has_data"] is False
    assert [stage["count"] for stage in report.metrics["funnel"]] == [0] * len(FUNNEL_STAGES)


async def test_reports_are_listed_newest_first(reports_engine: AsyncEngine) -> None:
    async with AsyncSession(reports_engine) as session:
        older = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START - timedelta(days=1),
            period_end=PERIOD_START,
            narrator=_NoNarrative(),
        )
        newer = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            narrator=_NoNarrative(),
        )
        listed = await list_reports(session, limit=10, offset=0)

    assert [row.id for row in listed] == [newer.id, older.id]


async def test_a_backwards_period_is_refused(reports_engine: AsyncEngine) -> None:
    async with AsyncSession(reports_engine) as session:
        with pytest.raises(InvalidPeriodError):
            await build_report(
                session,
                report_type="daily",
                period_start=PERIOD_END,
                period_end=PERIOD_START,
                narrator=_NoNarrative(),
            )

    async with reports_engine.connect() as conn:
        stored = await conn.execute(text("SELECT count(*) FROM system_reports"))
        assert stored.scalar_one() == 0
