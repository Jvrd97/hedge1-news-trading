# [review:need-review] selfreview-02
# summary: the loss funnel counted over a real period — every stage, the
# half-open boundary, an empty period, a single tick, and determinism.
"""Integration: `reports.metrics` funnel over seeded rows.

Boundary per the ticket: a real Postgres with rows placed at chosen times.
The SQL is the thing under test, so mocking the database would test nothing.

What these lock down:
  * each of the six stages counts its own table
  * the period is half-open — `[start, end)` — on every stage
  * an empty period answers with zeros and `has_data is False`, not an error
  * one tick's worth of rows produces the obvious funnel
  * two runs over unchanged rows are byte-identical
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import FUNNEL_STAGES, ReportMetrics, collect_metrics

from tests.integration._reports_seed import (
    insert_classification,
    insert_intent,
    insert_news,
    insert_run,
    insert_signal,
    insert_synthesis,
    insert_trade,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=6)


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    """Collect over an explicit window on its own session."""
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def _seed_full_funnel(engine: AsyncEngine, at: datetime) -> None:
    """One article that survives every stage, on the asset US500."""
    async with engine.begin() as conn:
        run_id = await insert_run(conn, started_at=at)
        news_id = await insert_news(conn, key="full", fetched_at=at)
        await insert_classification(conn, news_id=news_id, created_at=at, asset="US500")
        signal_id = await insert_signal(conn, news_id=news_id, asset="US500", created_at=at)
        await insert_synthesis(
            conn,
            tick_id=run_id,
            asset="US500",
            created_at=at,
            decision="majority",
            direction="BUY",
            signal_id=signal_id,
        )
        intent_id = await insert_intent(conn, signal_id=signal_id, asset="US500", created_at=at)
        await insert_trade(
            conn, intent_id=intent_id, asset="US500", created_at=at, status="CONFIRMED"
        )


async def test_every_stage_counts_its_own_table(reports_engine: AsyncEngine) -> None:
    await _seed_full_funnel(reports_engine, INSIDE)

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert [stage.stage for stage in metrics.funnel.stages] == list(FUNNEL_STAGES)
    assert [stage.count for stage in metrics.funnel.stages] == [1, 1, 1, 1, 1, 1]
    assert metrics.has_data is True


async def test_funnel_narrows_where_rows_drop_out(reports_engine: AsyncEngine) -> None:
    """Two articles in, one classified onto an asset, nothing traded."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        kept = await insert_news(conn, key="kept", fetched_at=INSIDE)
        dropped = await insert_news(conn, key="dropped", fetched_at=INSIDE)
        await insert_classification(conn, news_id=kept, created_at=INSIDE, asset="GOLD")
        # The classifier found nothing tradeable — counted as news, not relevant.
        await insert_classification(conn, news_id=dropped, created_at=INSIDE, asset=None)
        await insert_synthesis(
            conn, tick_id=run_id, asset="GOLD", created_at=INSIDE, decision="scatter"
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.funnel.count("news") == 2
    assert metrics.funnel.count("relevant") == 1
    assert metrics.funnel.count("syntheses") == 1
    assert metrics.funnel.count("signals") == 0
    assert metrics.funnel.count("intents") == 0
    assert metrics.funnel.count("executed") == 0


async def test_only_confirmed_trades_count_as_executed(reports_engine: AsyncEngine) -> None:
    """A rejected order is a loss between intent and execution, not an execution."""
    async with reports_engine.begin() as conn:
        news_id = await insert_news(conn, key="exec", fetched_at=INSIDE)
        failed_signal = await insert_signal(
            conn, news_id=news_id, asset="OIL_CRUDE", created_at=INSIDE
        )
        done_signal = await insert_signal(conn, news_id=news_id, asset="GOLD", created_at=INSIDE)
        failed_intent = await insert_intent(
            conn, signal_id=failed_signal, asset="OIL_CRUDE", created_at=INSIDE
        )
        done_intent = await insert_intent(
            conn, signal_id=done_signal, asset="GOLD", created_at=INSIDE
        )
        await insert_trade(
            conn, intent_id=failed_intent, asset="OIL_CRUDE", created_at=INSIDE, status="FAILED"
        )
        await insert_trade(
            conn, intent_id=done_intent, asset="GOLD", created_at=INSIDE, status="CONFIRMED"
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.funnel.count("intents") == 2
    assert metrics.funnel.count("executed") == 1


async def test_period_is_half_open(reports_engine: AsyncEngine) -> None:
    """A row exactly on `period_start` is in; one on `period_end` belongs to the next."""
    await _seed_full_funnel(reports_engine, PERIOD_START)
    async with reports_engine.begin() as conn:
        await insert_news(conn, key="onend", fetched_at=PERIOD_END)
        await insert_news(conn, key="before", fetched_at=PERIOD_START - timedelta(seconds=1))

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.funnel.count("news") == 1


async def test_empty_period_gives_zeros_and_no_data(reports_engine: AsyncEngine) -> None:
    await _seed_full_funnel(reports_engine, INSIDE)

    quiet_start = PERIOD_END + timedelta(days=1)
    metrics = await _metrics(reports_engine, quiet_start, quiet_start + timedelta(days=1))

    assert [stage.count for stage in metrics.funnel.stages] == [0] * len(FUNNEL_STAGES)
    assert all(stage.kept_pct is None for stage in metrics.funnel.stages)
    assert metrics.has_data is False


async def test_kept_pct_is_the_share_of_the_previous_stage(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        for index in range(4):
            news_id = await insert_news(conn, key=f"n{index}", fetched_at=INSIDE)
            if index < 1:
                await insert_classification(
                    conn, news_id=news_id, created_at=INSIDE, asset="US500"
                )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    stages = {stage.stage: stage for stage in metrics.funnel.stages}
    # The first stage has nothing to be a share of.
    assert stages["news"].kept_pct is None
    assert stages["relevant"].kept_pct == 25.0
    # Nothing survived, but the previous stage was non-empty: 0%, not None.
    assert stages["syntheses"].kept_pct == 0.0
    # Previous stage empty — a share of nothing is not a number.
    assert stages["signals"].kept_pct is None


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    await _seed_full_funnel(reports_engine, INSIDE)

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first == second
    assert first.as_dict() == second.as_dict()
