# [review:need-review] selfreview-03
# summary: what a period cost — the ledger split by stage, model and run, and
# the price of one signal and one executed trade.
"""Integration: `reports.metrics` money over seeded `llm_calls` rows.

`llm_calls` is the whole ledger: the filter, the classifier and every
consilium turn write a row there, so summing that one column counts each call
once. The other two places a price is stored — `news_classifications.cost_usd`
and `asset_synthesis.cost_usd` — are copies of the same spend, and adding them
in is how a run ends up billed twice.

The stage of a call is read from `llm_calls.decision`, which is what the
pipeline actually stamps: `relevant`/`irrelevant`/`filter_down_fail_closed`
for the gate, `classifier` for stage 1, `consilium_turn` for stage 3. Anything
else lands in `other` rather than disappearing.

What these lock down:
  * the stage split follows the decision tag, and its shape is fixed
  * spend is also split by model and by run
  * the price of one signal and one trade divide by the funnel's own counts
  * a period with no trades reports no price per trade — not a division by zero
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import (
    COST_STAGE_CLASSIFIER,
    COST_STAGE_CONSILIUM,
    COST_STAGE_FILTER,
    COST_STAGE_OTHER,
    COST_STAGES,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_intent,
    insert_llm_call,
    insert_news,
    insert_run,
    insert_signal,
    insert_trade,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=2)


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def test_spend_splits_by_stage(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="stages", fetched_at=INSIDE)
        for decision, cost in (
            ("relevant", "0.01"),
            ("irrelevant", "0.01"),
            ("filter_down_fail_closed", "0"),
            ("classifier", "0.20"),
            ("consilium_turn", "0.50"),
            ("something_new", "0.03"),
        ):
            await insert_llm_call(
                conn,
                news_id=news_id,
                created_at=INSIDE,
                decision=decision,
                cost_usd=cost,
                run_id=run_id,
            )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.cost.total_usd == Decimal("0.75")
    assert metrics.cost.stage(COST_STAGE_FILTER) == Decimal("0.02")
    assert metrics.cost.stage(COST_STAGE_CLASSIFIER) == Decimal("0.20")
    assert metrics.cost.stage(COST_STAGE_CONSILIUM) == Decimal("0.50")
    # An unknown tag is spend too; it must not vanish from the total.
    assert metrics.cost.stage(COST_STAGE_OTHER) == Decimal("0.03")
    assert metrics.cost.calls == 6


async def test_stage_shape_is_fixed_even_when_nothing_was_spent(
    reports_engine: AsyncEngine,
) -> None:
    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert [bucket.key for bucket in metrics.cost.by_stage] == list(COST_STAGES)
    assert metrics.cost.total_usd == Decimal("0")
    assert metrics.cost.per_run_usd is None
    assert metrics.cost.per_signal_usd is None
    assert metrics.cost.per_trade_usd is None


async def test_spend_splits_by_model(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="models", fetched_at=INSIDE)
        for model, cost in (
            ("gpt-4o-mini", "0.01"),
            ("gpt-4o-mini", "0.02"),
            ("gpt-5.5", "0.40"),
        ):
            await insert_llm_call(
                conn,
                news_id=news_id,
                created_at=INSIDE,
                decision="classifier",
                model=model,
                cost_usd=cost,
                run_id=run_id,
            )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    # Dearest model first — the reason to read the table at all.
    assert [(b.key, b.cost_usd, b.calls) for b in metrics.cost.by_model] == [
        ("gpt-5.5", Decimal("0.40"), 1),
        ("gpt-4o-mini", Decimal("0.03"), 2),
    ]


async def test_spend_splits_by_run(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        cheap = await insert_run(conn, started_at=INSIDE)
        dear = await insert_run(conn, started_at=INSIDE + timedelta(minutes=1))
        news_id = await insert_news(conn, key="runs", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            cost_usd="0.10",
            run_id=cheap,
        )
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="consilium_turn",
            cost_usd="0.30",
            run_id=dear,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert [(r.run_id, r.cost_usd) for r in metrics.cost.by_run] == [
        (dear, Decimal("0.30")),
        (cheap, Decimal("0.10")),
    ]
    assert metrics.cost.per_run_usd == Decimal("0.20")


async def test_a_call_with_no_run_is_reported_apart(reports_engine: AsyncEngine) -> None:
    """Rows written before the tick stamp existed are spend nobody can attribute."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="orphan", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            cost_usd="0.10",
            run_id=run_id,
        )
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            cost_usd="0.04",
            run_id=None,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.cost.total_usd == Decimal("0.14")
    assert metrics.cost.unattributed_usd == Decimal("0.04")
    assert [r.run_id for r in metrics.cost.by_run] == [run_id]


async def test_price_of_one_signal_and_one_trade(reports_engine: AsyncEngine) -> None:
    """The denominators are the funnel's own — one definition of "signal"."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="unit-price", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="consilium_turn",
            cost_usd="1.00",
            run_id=run_id,
        )
        first = await insert_signal(conn, news_id=news_id, asset="US500", created_at=INSIDE)
        second = await insert_signal(conn, news_id=news_id, asset="GOLD", created_at=INSIDE)
        intent_id = await insert_intent(conn, signal_id=first, asset="US500", created_at=INSIDE)
        rejected = await insert_intent(conn, signal_id=second, asset="GOLD", created_at=INSIDE)
        await insert_trade(
            conn, intent_id=intent_id, asset="US500", created_at=INSIDE, status="CONFIRMED"
        )
        await insert_trade(
            conn, intent_id=rejected, asset="GOLD", created_at=INSIDE, status="FAILED"
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.cost.per_signal_usd == Decimal("0.50")
    # One trade was confirmed; the rejected one bought nothing but cost the same.
    assert metrics.cost.per_trade_usd == Decimal("1.00")


async def test_calls_outside_the_period_are_not_billed(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="edges", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=PERIOD_START,
            decision="classifier",
            cost_usd="0.10",
            run_id=run_id,
        )
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=PERIOD_END,
            decision="classifier",
            cost_usd="9.99",
            run_id=run_id,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.cost.total_usd == Decimal("0.10")


async def test_money_survives_the_json_round_trip(reports_engine: AsyncEngine) -> None:
    """`metrics` is stored as JSONB, which has no Decimal — money travels as text."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="json", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            cost_usd="0.123456",
            run_id=run_id,
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.as_dict()["cost"]["total_usd"] == "0.123456"


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="det-cost", fetched_at=INSIDE)
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            cost_usd="0.07",
            run_id=run_id,
        )

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first.cost == second.cost
    assert first.as_dict() == second.as_dict()
