# [review:need-review] selfreview-04
# summary: reliability — failed runs with their error, failed trades with
# their broker reason, intents that never reached the broker.
"""Integration: `reports.metrics` reliability over seeded failures.

The question this group answers is not "how many things broke" but "what
broke, and what did it say". A counter of one failed trade is what the
operator already has on the dashboard; the reason the broker gave is what
turns it into something to act on.

What these tests lock down:
  * runs are counted per status, and a failed run carries its error text
  * a failed trade carries the broker's reason, both grouped and per case
  * a failed trade with no reason recorded is named `unrecorded`, not dropped
  * an intent that never produced a trade row is counted as never attempted
  * an empty period answers with zeros and no rates rather than dividing
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from src.reports.metrics import (
    RUN_STATUS_OTHER,
    RUN_STATUSES,
    UNRECORDED_FAILURE,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_intent,
    insert_news,
    insert_run,
    insert_signal,
    insert_trade,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=5)

BROKER_REASON = "broker rejected fill: MARKET_CLOSED"


async def _metrics(engine: AsyncEngine) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(
            session, period_start=PERIOD_START, period_end=PERIOD_END
        )


async def _intent(conn: AsyncConnection, *, asset: str, key: str) -> int:
    """A news → signal → intent chain, which is what an intent needs to exist."""
    news_id = await insert_news(conn, key=key, fetched_at=INSIDE)
    signal_id = await insert_signal(conn, news_id=news_id, asset=asset, created_at=INSIDE)
    return await insert_intent(conn, signal_id=signal_id, asset=asset, created_at=INSIDE)


async def test_runs_are_counted_per_status(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await insert_run(conn, started_at=INSIDE, finished_at=INSIDE, status="completed")
        await insert_run(
            conn,
            started_at=INSIDE,
            finished_at=INSIDE,
            status="failed",
            error="asyncpg.PostgresError: connection reset",
        )
        await insert_run(conn, started_at=INSIDE, status="running")

    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.runs == 3
    assert reliability.status_count("completed") == 1
    assert reliability.status_count("failed") == 1
    assert reliability.status_count("running") == 1
    # Fixed order, "other" last: the stored JSON and the UI never reshuffle.
    assert tuple(status for status, _ in reliability.by_status) == (
        *RUN_STATUSES,
        RUN_STATUS_OTHER,
    )
    assert reliability.run_failure_rate_pct == pytest.approx(33.33, abs=0.01)


async def test_a_failed_run_carries_its_error(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await insert_run(
            conn,
            started_at=INSIDE,
            finished_at=INSIDE,
            status="failed",
            error="capital.com timed out after 30s",
        )

    reliability = (await _metrics(reports_engine)).reliability

    assert len(reliability.failed_runs) == 1
    assert reliability.failed_runs[0].error == "capital.com timed out after 30s"


async def test_a_failed_trade_reports_the_broker_reason(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        intent_id = await _intent(conn, asset="US500", key="rej")
        await insert_trade(
            conn,
            intent_id=intent_id,
            asset="US500",
            created_at=INSIDE,
            status="FAILED",
            failure_reason=BROKER_REASON,
        )

    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.failed_trades == 1
    assert reliability.by_failure == ((BROKER_REASON, 1),)
    assert len(reliability.failures) == 1
    assert reliability.failures[0].asset == "US500"
    assert reliability.failures[0].reason == BROKER_REASON


async def test_a_failed_trade_without_a_reason_is_named_unrecorded(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        intent_id = await _intent(conn, asset="GOLD", key="silent")
        await insert_trade(
            conn,
            intent_id=intent_id,
            asset="GOLD",
            created_at=INSIDE,
            status="FAILED",
            failure_reason=None,
        )

    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.failed_trades == 1
    assert reliability.by_failure == ((UNRECORDED_FAILURE, 1),)
    assert reliability.failures[0].reason is None


async def test_an_intent_with_no_trade_never_reached_the_broker(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _intent(conn, asset="OIL_CRUDE", key="stranded")
        attempted = await _intent(conn, asset="US500", key="attempted")
        await insert_trade(
            conn,
            intent_id=attempted,
            asset="US500",
            created_at=INSIDE,
            status="CONFIRMED",
        )

    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.intents == 2
    assert reliability.intents_without_trade == 1
    assert reliability.confirmed_trades == 1


async def test_a_pending_trade_is_unresolved_not_failed(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        intent_id = await _intent(conn, asset="US500", key="stuck")
        await insert_trade(
            conn,
            intent_id=intent_id,
            asset="US500",
            created_at=INSIDE,
            status="PENDING",
        )

    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.unresolved_trades == 1
    assert reliability.failed_trades == 0
    assert reliability.failure_rate_pct == 0.0


async def test_an_empty_period_reports_zeros_and_no_rates(
    reports_engine: AsyncEngine,
) -> None:
    reliability = (await _metrics(reports_engine)).reliability

    assert reliability.runs == 0
    assert reliability.intents == 0
    assert reliability.failed_trades == 0
    assert reliability.failed_runs == ()
    assert reliability.failures == ()
    assert reliability.by_failure == ()
    # No attempts is not a 0% failure rate: there was nothing to divide by.
    assert reliability.failure_rate_pct is None
    assert reliability.run_failure_rate_pct is None


async def test_the_group_survives_a_round_trip_to_json(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await insert_run(conn, started_at=INSIDE, status="failed", error="boom")
        intent_id = await _intent(conn, asset="US500", key="json")
        await insert_trade(
            conn,
            intent_id=intent_id,
            asset="US500",
            created_at=INSIDE,
            status="FAILED",
            failure_reason=BROKER_REASON,
        )

    stored = (await _metrics(reports_engine)).as_dict()["reliability"]

    assert stored["failed_trades"] == 1
    assert stored["by_failure"] == [{"reason": BROKER_REASON, "count": 1}]
    assert stored["failed_runs"][0]["error"] == "boom"
