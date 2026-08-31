# [review:need-review] selfreview-03
# summary: how long the period took — whole runs from orchestrator_runs, the
# two stages that record latency, and the slowest individual calls.
"""Integration: `reports.metrics` durations over seeded runs and stages.

A whole tick is measured from `orchestrator_runs`: `finished_at - started_at`.
A run still in flight has no end, so it is counted and left untimed rather
than being given a duration it does not have.

Per-stage duration comes from the two tables that record one: the `latency_ms`
of `news_classifications` and of `asset_synthesis`. `llm_calls` has no
duration column at all, so the slowest calls are read from those same two
tables — the ticket's "slowest calls" with the only clock the schema keeps.

What these lock down:
  * a finished run is timed, an unfinished one is counted and not timed
  * each stage reports its own call count, total, average and worst latency
  * the slowest list is ordered worst-first, capped, and names its subject
  * an empty period answers with zeros and no averages rather than raising
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import (
    LATENCY_STAGE_CLASSIFICATION,
    LATENCY_STAGE_SYNTHESIS,
    LATENCY_STAGES,
    MAX_SLOWEST_CALLS,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_classification,
    insert_news,
    insert_run,
    insert_synthesis,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=5)

MS_PER_SECOND = 1000


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def test_a_finished_run_is_timed_end_to_end(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await insert_run(
            conn, started_at=INSIDE, finished_at=INSIDE + timedelta(seconds=90)
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.speed.runs == 1
    assert metrics.speed.finished_runs == 1
    assert metrics.speed.total_run_ms == 90 * MS_PER_SECOND
    assert metrics.speed.avg_run_ms == 90 * MS_PER_SECOND
    assert metrics.speed.max_run_ms == 90 * MS_PER_SECOND


async def test_an_unfinished_run_is_counted_but_not_timed(
    reports_engine: AsyncEngine,
) -> None:
    """A run still in flight has no end; averaging it in would invent a number."""
    async with reports_engine.begin() as conn:
        await insert_run(
            conn, started_at=INSIDE, finished_at=INSIDE + timedelta(seconds=10)
        )
        await insert_run(
            conn,
            started_at=INSIDE + timedelta(minutes=1),
            finished_at=None,
            status="running",
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.speed.runs == 2
    assert metrics.speed.finished_runs == 1
    assert metrics.speed.unfinished_runs == 1
    assert metrics.speed.avg_run_ms == 10 * MS_PER_SECOND


async def test_each_stage_reports_its_own_latency(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="latency", fetched_at=INSIDE)
        await insert_classification(
            conn, news_id=news_id, created_at=INSIDE, asset="US500", latency_ms=400
        )
        second_news = await insert_news(conn, key="latency2", fetched_at=INSIDE)
        await insert_classification(
            conn, news_id=second_news, created_at=INSIDE, asset="GOLD", latency_ms=600
        )
        await insert_synthesis(
            conn,
            tick_id=run_id,
            asset="US500",
            created_at=INSIDE,
            decision="majority",
            latency_ms=9000,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    classification = metrics.speed.stage(LATENCY_STAGE_CLASSIFICATION)
    assert classification.calls == 2
    assert classification.total_ms == 1000
    assert classification.avg_ms == 500.0
    assert classification.max_ms == 600

    synthesis = metrics.speed.stage(LATENCY_STAGE_SYNTHESIS)
    assert synthesis.calls == 1
    assert synthesis.total_ms == 9000


async def test_slowest_calls_come_worst_first_and_name_their_subject(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="slow", fetched_at=INSIDE)
        await insert_classification(
            conn, news_id=news_id, created_at=INSIDE, asset="US500", latency_ms=300
        )
        await insert_synthesis(
            conn,
            tick_id=run_id,
            asset="GOLD",
            created_at=INSIDE,
            decision="veto",
            latency_ms=42_000,
            model="claude-opus",
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    worst, second = metrics.speed.slowest_calls
    assert worst.stage == LATENCY_STAGE_SYNTHESIS
    assert worst.latency_ms == 42_000
    assert worst.asset == "GOLD"
    assert worst.run_id == run_id
    assert worst.model == "claude-opus"
    assert second.stage == LATENCY_STAGE_CLASSIFICATION
    assert second.news_id == news_id


async def test_slowest_list_is_capped(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        for index in range(MAX_SLOWEST_CALLS + 3):
            news_id = await insert_news(conn, key=f"many{index:03d}", fetched_at=INSIDE)
            await insert_classification(
                conn,
                news_id=news_id,
                created_at=INSIDE,
                asset="US500",
                latency_ms=100 + index,
            )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert len(metrics.speed.slowest_calls) == MAX_SLOWEST_CALLS
    assert metrics.speed.slowest_calls[0].latency_ms == 100 + MAX_SLOWEST_CALLS + 2


async def test_runs_outside_the_period_are_not_timed(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await insert_run(
            conn, started_at=PERIOD_END, finished_at=PERIOD_END + timedelta(minutes=5)
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.speed.runs == 0


async def test_empty_period_gives_zeros_and_no_averages(
    reports_engine: AsyncEngine,
) -> None:
    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.speed.runs == 0
    assert metrics.speed.total_run_ms == 0
    assert metrics.speed.avg_run_ms is None
    assert metrics.speed.max_run_ms is None
    assert [stage.stage for stage in metrics.speed.by_stage] == list(LATENCY_STAGES)
    assert all(stage.avg_ms is None for stage in metrics.speed.by_stage)
    assert metrics.speed.slowest_calls == ()


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(
            conn, started_at=INSIDE, finished_at=INSIDE + timedelta(seconds=30)
        )
        await insert_synthesis(
            conn,
            tick_id=run_id,
            asset="US500",
            created_at=INSIDE,
            decision="majority",
            latency_ms=1234,
        )

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first.speed == second.speed
    assert first.as_dict() == second.as_dict()
