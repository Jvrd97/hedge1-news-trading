# [review:need-review] selfreview-04
# summary: consilium seats — veto frequency, analyst concessions and the
# confidence distribution, one row per seat.
"""Integration: `reports.metrics` behaviour of the consilium seats.

Three seats vote on every synthesis and one of them can veto the other two.
Whether that arrangement is working is a question about the seats, not about
the outcome: how often the critic vetoes, how often a seat argues a direction
in the discussion and then abstains from voting for it, and how confident each
seat is when it does vote.

The concession rule is a heuristic over the transcript and the tests pin it
down from both sides — what counts and what deliberately does not.

What these tests lock down:
  * each seat reports its own verdicts, vetoes and abstentions
  * a seat that argued one direction and then abstained is a concession
  * a seat that voted the direction it argued is not
  * a seat that named both directions is not — that is a survey, not a stance
  * confidences land in the declared buckets, in a fixed order
  * an empty period lists no seats and no rates rather than dividing
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from src.analysis.consilium.moderator import (
    ANALYST_AGENT,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
)
from src.reports.metrics import (
    CONFIDENCE_BUCKET_LABELS,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_run,
    insert_synthesis,
    insert_turn,
    insert_verdict,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=5)


async def _metrics(engine: AsyncEngine) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(
            session, period_start=PERIOD_START, period_end=PERIOD_END
        )


async def _synthesis(conn: AsyncConnection, *, asset: str = "US500") -> int:
    run_id = await insert_run(conn, started_at=INSIDE, finished_at=INSIDE)
    return await insert_synthesis(
        conn, tick_id=run_id, asset=asset, created_at=INSIDE, decision="majority"
    )


async def test_each_seat_reports_its_own_verdicts_and_vetoes(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_verdict(
            conn,
            synthesis_id=synthesis_id,
            agent=COORDINATOR_AGENT,
            has_veto=False,
            direction="BUY",
            confidence="0.8000",
        )
        await insert_verdict(
            conn,
            synthesis_id=synthesis_id,
            agent=ANALYST_AGENT,
            has_veto=False,
            direction="BUY",
            confidence="0.7000",
        )
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=CRITIC_AGENT, has_veto=True
        )

    seats = (await _metrics(reports_engine)).seats

    assert seats.verdicts == 3
    assert seats.syntheses == 1
    assert tuple(seat.seat for seat in seats.by_seat) == (
        ANALYST_AGENT,
        COORDINATOR_AGENT,
        CRITIC_AGENT,
    )
    critic = seats.seat(CRITIC_AGENT)
    assert critic.vetoes == 1
    assert critic.veto_pct == 100.0
    assert critic.abstentions == 1
    assert seats.seat(ANALYST_AGENT).vetoes == 0
    assert seats.seat(ANALYST_AGENT).directional == 1


async def test_arguing_a_direction_and_then_abstaining_is_a_concession(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_turn(
            conn,
            synthesis_id=synthesis_id,
            turn_idx=0,
            agent=ANALYST_AGENT,
            content="The structural read favours a BUY here.",
            created_at=INSIDE,
        )
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=ANALYST_AGENT, has_veto=False
        )

    analyst = (await _metrics(reports_engine)).seats.seat(ANALYST_AGENT)

    assert analyst.abstentions == 1
    assert analyst.concessions == 1
    assert analyst.concession_pct == 100.0


async def test_voting_the_direction_it_argued_is_not_a_concession(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_turn(
            conn,
            synthesis_id=synthesis_id,
            turn_idx=0,
            agent=ANALYST_AGENT,
            content="I argue for a BUY.",
            created_at=INSIDE,
        )
        await insert_verdict(
            conn,
            synthesis_id=synthesis_id,
            agent=ANALYST_AGENT,
            has_veto=False,
            direction="BUY",
            confidence="0.9000",
        )

    analyst = (await _metrics(reports_engine)).seats.seat(ANALYST_AGENT)

    assert analyst.abstentions == 0
    assert analyst.concessions == 0
    assert analyst.concession_pct is None


async def test_naming_both_directions_is_not_a_concession(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_turn(
            conn,
            synthesis_id=synthesis_id,
            turn_idx=0,
            agent=ANALYST_AGENT,
            content="The case for BUY is thin and the case for SELL is thinner.",
            created_at=INSIDE,
        )
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=ANALYST_AGENT, has_veto=False
        )

    analyst = (await _metrics(reports_engine)).seats.seat(ANALYST_AGENT)

    assert analyst.abstentions == 1
    # Weighing both sides is a survey of the options, not a position given up.
    assert analyst.concessions == 0
    assert analyst.concession_pct == 0.0


async def test_a_silent_seat_that_abstains_is_not_a_concession(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_turn(
            conn,
            synthesis_id=synthesis_id,
            turn_idx=0,
            agent=CRITIC_AGENT,
            content="PASS",
            created_at=INSIDE,
        )
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=CRITIC_AGENT, has_veto=False
        )

    critic = (await _metrics(reports_engine)).seats.seat(CRITIC_AGENT)

    assert critic.abstentions == 1
    assert critic.concessions == 0


async def test_confidence_lands_in_the_declared_buckets(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        first = await _synthesis(conn, asset="US500")
        second = await _synthesis(conn, asset="GOLD")
        await insert_verdict(
            conn,
            synthesis_id=first,
            agent=ANALYST_AGENT,
            has_veto=False,
            direction="BUY",
            confidence="0.4000",
        )
        await insert_verdict(
            conn,
            synthesis_id=second,
            agent=ANALYST_AGENT,
            has_veto=False,
            direction="BUY",
            confidence="0.9500",
        )

    seats = (await _metrics(reports_engine)).seats
    analyst = seats.seat(ANALYST_AGENT)

    assert seats.bucket_labels == CONFIDENCE_BUCKET_LABELS
    assert tuple(label for label, _ in analyst.confidence_buckets) == (
        CONFIDENCE_BUCKET_LABELS
    )
    assert [count for _, count in analyst.confidence_buckets] == [1, 0, 0, 1]
    assert analyst.avg_confidence == 0.675
    assert analyst.min_confidence == 0.4
    assert analyst.max_confidence == 0.95


async def test_an_abstention_carries_no_confidence(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=ANALYST_AGENT, has_veto=False
        )

    analyst = (await _metrics(reports_engine)).seats.seat(ANALYST_AGENT)

    assert analyst.confidence_scored == 0
    assert analyst.avg_confidence is None
    assert analyst.min_confidence is None
    assert analyst.max_confidence is None


async def test_an_empty_period_lists_no_seats(reports_engine: AsyncEngine) -> None:
    seats = (await _metrics(reports_engine)).seats

    assert seats.verdicts == 0
    assert seats.syntheses == 0
    assert seats.by_seat == ()
    assert seats.bucket_labels == CONFIDENCE_BUCKET_LABELS
    with pytest.raises(KeyError):
        seats.seat(ANALYST_AGENT)


async def test_the_group_survives_a_round_trip_to_json(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        synthesis_id = await _synthesis(conn)
        await insert_turn(
            conn,
            synthesis_id=synthesis_id,
            turn_idx=0,
            agent=ANALYST_AGENT,
            content="A BUY is the read.",
            created_at=INSIDE,
        )
        await insert_verdict(
            conn, synthesis_id=synthesis_id, agent=ANALYST_AGENT, has_veto=False
        )

    stored = (await _metrics(reports_engine)).as_dict()["seats"]

    assert stored["bucket_labels"] == list(CONFIDENCE_BUCKET_LABELS)
    assert stored["by_seat"][0]["seat"] == ANALYST_AGENT
    assert stored["by_seat"][0]["concessions"] == 1
