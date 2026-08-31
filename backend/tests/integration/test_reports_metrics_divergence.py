# [review:need-review] selfreview-03
# summary: stage-1 vs stage-2 direction divergence — the named cases, the
# kinds, and the asset/run/both-sides detail each case has to carry.
"""Integration: `reports.metrics` divergence between the two analysis stages.

Stage 1 (`news_classifications.direction`) reads one article. Stage 2
(`asset_synthesis.direction`) reads every article of one asset in one tick and
speaks for the asset. When the two disagree, the work of stage 1 was spent and
thrown away — the gap that was picked apart by hand over run #17.

The two stages are joined the way `analysis.repo` already joins them: through
`llm_calls.run_id` on `news_id`, which is the only record of which tick saw
which article.

What these lock down:
  * a tradeable stage-1 direction dropped by stage 2 is a `dropped` case
  * a stage-2 direction no classification proposed is `invented`
  * BUY against SELL is `flipped`
  * agreement is counted, not listed
  * every case names the asset, the run, and both sides — not just a counter
  * an empty period answers with zeros rather than raising
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import (
    DIVERGENCE_DROPPED,
    DIVERGENCE_FLIPPED,
    DIVERGENCE_INVENTED,
    DIVERGENCE_KINDS,
    MAX_DIVERGENCE_CASES,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_classification,
    insert_llm_call,
    insert_news,
    insert_run,
    insert_synthesis,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=4)


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def _seed_chain(
    engine: AsyncEngine,
    *,
    key: str,
    asset: str,
    stage1: list[str | None],
    stage2: str | None,
    at: datetime = INSIDE,
) -> int:
    """One asset in one run: `stage1` classifications, then one synthesis.

    Each classification is stamped into the run through an `llm_calls` row,
    which is exactly how the pipeline records that this tick saw this article.
    Returns the run id.
    """
    async with engine.begin() as conn:
        run_id = await insert_run(conn, started_at=at)
        for index, direction in enumerate(stage1):
            news_id = await insert_news(conn, key=f"{key}{index}", fetched_at=at)
            await insert_classification(
                conn, news_id=news_id, created_at=at, asset=asset, direction=direction
            )
            await insert_llm_call(
                conn, news_id=news_id, created_at=at, decision="classifier", run_id=run_id
            )
        await insert_synthesis(
            conn,
            tick_id=run_id,
            asset=asset,
            created_at=at,
            decision="majority",
            direction=stage2,
        )
    return run_id


async def test_stage_one_buy_dropped_by_stage_two_is_a_case(
    reports_engine: AsyncEngine,
) -> None:
    """The classifier said BUY, the consilium said NONE — work spent, nothing kept."""
    await _seed_chain(reports_engine, key="drop", asset="US500", stage1=["BUY"], stage2="NONE")

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.count(DIVERGENCE_DROPPED) == 1
    assert metrics.divergence.compared == 1
    assert metrics.divergence.agreed == 0


async def test_case_names_the_asset_the_run_and_both_sides(
    reports_engine: AsyncEngine,
) -> None:
    """A counter alone cannot be looked into; a case has to be openable."""
    run_id = await _seed_chain(
        reports_engine, key="detail", asset="GOLD", stage1=["BUY", "BUY"], stage2="NONE"
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    (case,) = metrics.divergence.cases
    assert case.kind == DIVERGENCE_DROPPED
    assert case.asset == "GOLD"
    assert case.run_id == run_id
    assert case.stage2 == "NONE"
    assert case.stage1 == (("BUY", 2),)


async def test_direction_nobody_proposed_is_invented(reports_engine: AsyncEngine) -> None:
    """Stage 2 traded on a direction no classification of that asset carried."""
    await _seed_chain(
        reports_engine, key="inv", asset="OIL_CRUDE", stage1=["NONE"], stage2="BUY"
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.count(DIVERGENCE_INVENTED) == 1
    assert metrics.divergence.cases[0].stage2 == "BUY"


async def test_opposite_directions_are_flipped(reports_engine: AsyncEngine) -> None:
    await _seed_chain(reports_engine, key="flip", asset="US500", stage1=["BUY"], stage2="SELL")

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.count(DIVERGENCE_FLIPPED) == 1
    assert metrics.divergence.cases[0].stage1 == (("BUY", 1),)


async def test_agreement_is_counted_but_not_listed(reports_engine: AsyncEngine) -> None:
    """Stage 2 picking one of the directions stage 1 proposed is not a divergence."""
    await _seed_chain(
        reports_engine, key="agree", asset="US500", stage1=["BUY", "SELL"], stage2="BUY"
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.compared == 1
    assert metrics.divergence.agreed == 1
    assert metrics.divergence.cases == ()
    assert all(count == 0 for _, count in metrics.divergence.by_kind)


async def test_both_stages_silent_is_agreement(reports_engine: AsyncEngine) -> None:
    """Nothing tradeable proposed, nothing traded — the stages agree."""
    await _seed_chain(
        reports_engine, key="quiet", asset="GOLD", stage1=["NONE"], stage2="NONE"
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.agreed == 1
    assert metrics.divergence.cases == ()


async def test_only_classifications_of_the_same_run_are_compared(
    reports_engine: AsyncEngine,
) -> None:
    """A BUY from another tick must not be read as this tick's stage-1 verdict."""
    async with reports_engine.begin() as conn:
        earlier_run = await insert_run(conn, started_at=INSIDE)
        later_run = await insert_run(conn, started_at=INSIDE + timedelta(minutes=5))
        news_id = await insert_news(conn, key="other-run", fetched_at=INSIDE)
        await insert_classification(
            conn, news_id=news_id, created_at=INSIDE, asset="US500", direction="BUY"
        )
        await insert_llm_call(
            conn,
            news_id=news_id,
            created_at=INSIDE,
            decision="classifier",
            run_id=earlier_run,
        )
        await insert_synthesis(
            conn,
            tick_id=later_run,
            asset="US500",
            created_at=INSIDE + timedelta(minutes=5),
            decision="majority",
            direction="NONE",
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.compared == 1
    assert metrics.divergence.agreed == 1


async def test_kind_shape_is_fixed_on_an_empty_period(reports_engine: AsyncEngine) -> None:
    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert [kind for kind, _ in metrics.divergence.by_kind] == list(DIVERGENCE_KINDS)
    assert metrics.divergence.compared == 0
    assert metrics.divergence.agreed == 0
    assert metrics.divergence.cases == ()
    assert metrics.divergence.truncated is False


async def test_case_list_is_capped_and_says_so(reports_engine: AsyncEngine) -> None:
    """A pathological period must not push an unbounded list into the JSONB."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        for index in range(MAX_DIVERGENCE_CASES + 2):
            news_id = await insert_news(conn, key=f"cap{index:03d}", fetched_at=INSIDE)
            asset = f"ASSET{index}"
            await insert_classification(
                conn, news_id=news_id, created_at=INSIDE, asset=asset, direction="BUY"
            )
            await insert_llm_call(
                conn,
                news_id=news_id,
                created_at=INSIDE,
                decision="classifier",
                run_id=run_id,
            )
            await insert_synthesis(
                conn,
                tick_id=run_id,
                asset=asset,
                created_at=INSIDE,
                decision="veto",
                direction="NONE",
            )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.count(DIVERGENCE_DROPPED) == MAX_DIVERGENCE_CASES + 2
    assert len(metrics.divergence.cases) == MAX_DIVERGENCE_CASES
    assert metrics.divergence.truncated is True


async def test_syntheses_outside_the_period_are_not_compared(
    reports_engine: AsyncEngine,
) -> None:
    await _seed_chain(
        reports_engine,
        key="late",
        asset="US500",
        stage1=["BUY"],
        stage2="NONE",
        at=PERIOD_END,
    )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.divergence.compared == 0


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    await _seed_chain(reports_engine, key="det", asset="US500", stage1=["BUY"], stage2="NONE")

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first.divergence == second.divergence
    assert first.as_dict() == second.as_dict()
