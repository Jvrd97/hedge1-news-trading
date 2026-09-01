"""Unit: consilium.aggregator — deterministic majority + critic-veto rule.

Table-driven over the verdict combinations the PRD enumerates:
  * unanimous BUY (3/3)
  * majority BUY (2/3) without veto
  * majority BUY (2/3) overridden by a Gemini NONE veto at confidence >= threshold
  * a sub-threshold Gemini NONE does NOT veto
  * scatter (all three different) -> NONE
  * degraded 2-agent unanimous (2/2) -> trade
  * degraded 2-agent split (1/1) -> NONE
"""

from __future__ import annotations

from decimal import Decimal

from src.analysis.consilium import (
    ANALYST_AGENT,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
    OPTIMIST_AGENT,
    Verdict,
)
from src.analysis.consilium.aggregator import AggregatedDecision, aggregate

_THRESHOLD = 0.8


def _v(agent: str, direction: str | None, confidence: float) -> Verdict:
    return Verdict(
        agent=agent,
        direction=direction,
        confidence=Decimal(str(confidence)),
        rationale="r",
        has_veto=False,
    )


def _aggregate(verdicts: list[Verdict]) -> AggregatedDecision:
    return aggregate(
        verdicts, critic_agent=CRITIC_AGENT, veto_threshold=_THRESHOLD
    )


def test_unanimous_buy() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.9),
            _v(ANALYST_AGENT, "BUY", 0.7),
            _v(CRITIC_AGENT, "BUY", 0.8),
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    # mean of all three agreeing confidences
    assert result.confidence == Decimal("0.8")
    assert set(result.majority_agents) == {COORDINATOR_AGENT, ANALYST_AGENT, CRITIC_AGENT}


def test_majority_buy_without_veto() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.8),
            _v(ANALYST_AGENT, "BUY", 0.6),
            _v(CRITIC_AGENT, "SELL", 0.5),
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    # mean of the two agreeing (GPT + DeepSeek)
    assert result.confidence == Decimal("0.7")
    assert set(result.majority_agents) == {COORDINATOR_AGENT, ANALYST_AGENT}


def test_gemini_veto_overrides_majority() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.9),
            _v(ANALYST_AGENT, "BUY", 0.85),
            _v(CRITIC_AGENT, None, 0.9),  # NONE at >= threshold
        ]
    )
    assert result.direction is None
    assert result.has_veto is True
    assert result.majority_agents == []


def test_gemini_none_below_threshold_does_not_veto() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.9),
            _v(ANALYST_AGENT, "BUY", 0.85),
            _v(CRITIC_AGENT, None, 0.5),  # NONE but below threshold
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    assert set(result.majority_agents) == {COORDINATOR_AGENT, ANALYST_AGENT}


def test_scatter_returns_none() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.6),
            _v(ANALYST_AGENT, "SELL", 0.6),
            _v(CRITIC_AGENT, None, 0.4),
        ]
    )
    assert result.direction is None
    assert result.has_veto is False
    assert result.majority_agents == []


def test_degraded_two_agent_unanimous() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "SELL", 0.7),
            _v(ANALYST_AGENT, "SELL", 0.9),
        ]
    )
    assert result.direction == "SELL"
    assert result.has_veto is False
    assert result.confidence == Decimal("0.8")
    assert set(result.majority_agents) == {COORDINATOR_AGENT, ANALYST_AGENT}


def test_degraded_two_agent_split_returns_none() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.7),
            _v(ANALYST_AGENT, "SELL", 0.7),
        ]
    )
    assert result.direction is None
    assert result.majority_agents == []


def test_empty_verdicts_returns_none() -> None:
    result = _aggregate([])
    assert result.direction is None
    assert result.has_veto is False


# ── the fourth seat (consilium-optimist-01) ─────────────────────────────────
#
# The optimist joins as an ordinary voter: it holds no veto and gets no extra
# weight. What changes is the arithmetic, so these lock down the combinations a
# fourth voice makes possible and the three-seat table could not produce.


def test_four_seats_split_two_two_is_no_trade() -> None:
    """An even split has no strict plurality — the tie is not broken by seat."""
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.7),
            _v(OPTIMIST_AGENT, "BUY", 0.8),
            _v(ANALYST_AGENT, "SELL", 0.7),
            _v(CRITIC_AGENT, "SELL", 0.7),
        ]
    )

    assert result.direction is None
    assert result.reason == "scatter"


def test_four_seats_three_to_one_carries() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.8),
            _v(OPTIMIST_AGENT, "BUY", 0.8),
            _v(ANALYST_AGENT, "BUY", 0.8),
            _v(CRITIC_AGENT, "SELL", 0.6),
        ]
    )

    assert result.direction == "BUY"
    assert OPTIMIST_AGENT in result.majority_agents


def test_the_optimist_holds_no_veto() -> None:
    """Only the critic can kill a majority on its own — the mirror seat cannot."""
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.8),
            _v(ANALYST_AGENT, "BUY", 0.8),
            _v(CRITIC_AGENT, "BUY", 0.7),
            _v(OPTIMIST_AGENT, None, 0.95),
        ]
    )

    assert result.direction == "BUY"
    assert result.has_veto is False


def test_the_critic_still_vetoes_over_a_four_seat_majority() -> None:
    result = _aggregate(
        [
            _v(COORDINATOR_AGENT, "BUY", 0.8),
            _v(ANALYST_AGENT, "BUY", 0.8),
            _v(OPTIMIST_AGENT, "BUY", 0.9),
            _v(CRITIC_AGENT, None, 0.9),
        ]
    )

    assert result.direction is None
    assert result.reason == "veto"


def test_the_optimist_alone_cannot_carry_a_trade() -> None:
    """One voice is not a majority — the floor of two votes still applies."""
    result = _aggregate(
        [
            _v(OPTIMIST_AGENT, "BUY", 0.9),
            _v(COORDINATOR_AGENT, None, 0.6),
            _v(ANALYST_AGENT, None, 0.6),
            _v(CRITIC_AGENT, None, 0.6),
        ]
    )

    assert result.direction is None
