# [review:need-review] selfreview-02
# summary: refusal-reason counters read from the aggregator tag the moderator
# persists, plus the veto cross-check against consilium_verdicts.
"""Integration: `reports.metrics` refusal reasons over seeded syntheses.

The aggregator tag is not a column — the moderator writes it into
`asset_synthesis.raw_response` under the key `decision` (ADR-0026). These
tests pin that contract: change the key and they go red.

What these lock down:
  * every aggregator tag gets its own counter, zeros included
  * the shape is fixed — the same keys in the same order on every period
  * a synthesis written without the key lands in `unrecorded`, not silently
  * the veto counter is cross-checked against `consilium_verdicts.has_veto`
  * the period is half-open here too
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.metrics import REFUSAL_REASONS, UNRECORDED_REASON, ReportMetrics, collect_metrics

from tests.integration._reports_seed import insert_run, insert_synthesis, insert_verdict

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=3)


async def _metrics(engine: AsyncEngine, start: datetime, end: datetime) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(session, period_start=start, period_end=end)


async def test_each_aggregator_tag_gets_its_own_counter(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        for index, reason in enumerate(REFUSAL_REASONS):
            await insert_synthesis(
                conn,
                tick_id=run_id,
                asset=f"ASSET{index}",
                created_at=INSIDE,
                decision=reason,
            )
        # A second veto, so at least one counter is above one.
        await insert_synthesis(
            conn, tick_id=run_id, asset="EXTRA", created_at=INSIDE, decision="veto"
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.refusals.count("veto") == 2
    assert all(metrics.refusals.count(reason) >= 1 for reason in REFUSAL_REASONS)


async def test_reason_shape_is_fixed_even_when_nothing_matched(
    reports_engine: AsyncEngine,
) -> None:
    """A quiet period still reports every tag at zero — the table never reshuffles."""
    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert [reason for reason, _ in metrics.refusals.by_reason] == [
        *REFUSAL_REASONS,
        UNRECORDED_REASON,
    ]
    assert all(count == 0 for _, count in metrics.refusals.by_reason)
    assert metrics.refusals.veto_verdicts == 0
    assert metrics.has_data is False


async def test_synthesis_without_the_tag_is_counted_as_unrecorded(
    reports_engine: AsyncEngine,
) -> None:
    """The single-agent synthesizer writes no `decision` key; it must not vanish."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=INSIDE, decision=None
        )
        await insert_synthesis(
            conn, tick_id=run_id, asset="GOLD", created_at=INSIDE, decision="veto"
        )

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.refusals.count(UNRECORDED_REASON) == 1
    assert metrics.refusals.count("veto") == 1
    assert metrics.has_data is True


async def test_veto_verdicts_come_from_consilium_verdicts(
    reports_engine: AsyncEngine,
) -> None:
    """`has_veto` on the seat that used it — a second view on the same event."""
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        vetoed = await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=INSIDE, decision="veto"
        )
        await insert_verdict(conn, synthesis_id=vetoed, agent="critic", has_veto=True)
        await insert_verdict(conn, synthesis_id=vetoed, agent="analyst", has_veto=False)
        passed = await insert_synthesis(
            conn, tick_id=run_id, asset="GOLD", created_at=INSIDE, decision="majority"
        )
        await insert_verdict(conn, synthesis_id=passed, agent="critic", has_veto=False)

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.refusals.veto_verdicts == 1


async def test_reasons_outside_the_period_are_not_counted(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=PERIOD_START, decision="veto"
        )
        await insert_synthesis(
            conn, tick_id=run_id, asset="GOLD", created_at=PERIOD_END, decision="veto"
        )
        vetoed = await insert_synthesis(
            conn,
            tick_id=run_id,
            asset="OIL_CRUDE",
            created_at=PERIOD_END + timedelta(hours=1),
            decision="veto",
        )
        await insert_verdict(conn, synthesis_id=vetoed, agent="critic", has_veto=True)

    metrics = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert metrics.refusals.count("veto") == 1
    assert metrics.refusals.veto_verdicts == 0


async def test_two_runs_over_unchanged_rows_agree(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        for index, reason in enumerate(("veto", "scatter", "majority")):
            await insert_synthesis(
                conn,
                tick_id=run_id,
                asset=f"A{index}",
                created_at=INSIDE,
                decision=reason,
            )

    first = await _metrics(reports_engine, PERIOD_START, PERIOD_END)
    second = await _metrics(reports_engine, PERIOD_START, PERIOD_END)

    assert first.refusals == second.refusals
    assert first.as_dict() == second.as_dict()
