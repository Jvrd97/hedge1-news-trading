# [review:need-review] run11-07-veto-calibration
# summary: unit tests for the veto calibration statistics over persisted verdicts.
"""Unit: consilium.veto_stats — how often the critic veto kills a majority.

The aggregation rule lets a single critic NONE override two agreeing analysts.
Nobody knew how many signals that costs, so the threshold could not be tuned on
evidence. These tests pin the counting rule that answers it:

  * a majority that no critic NONE opposes is not "blockable"
  * a critic NONE against a majority is recorded with its confidence, so the
    same sample can be replayed at any candidate threshold
  * a veto over a synthesis that had no majority anyway costs no signal
"""

from __future__ import annotations

from decimal import Decimal

from src.analysis.consilium import ANALYST_AGENT, COORDINATOR_AGENT, CRITIC_AGENT, Verdict
from src.analysis.consilium.veto_stats import (
    CANDIDATE_THRESHOLDS,
    VetoStats,
    format_report,
    summarize_veto,
)

_THRESHOLD = 0.8


def _v(agent: str, direction: str | None, confidence: float | None) -> Verdict:
    return Verdict(
        agent=agent,
        direction=direction,
        confidence=None if confidence is None else Decimal(str(confidence)),
        rationale="r",
        has_veto=False,
    )


def _summarize(groups: dict[int, list[Verdict]]) -> VetoStats:
    return summarize_veto(groups, critic_agent=CRITIC_AGENT)


def test_unopposed_majority_is_not_blockable() -> None:
    stats = _summarize(
        {
            1: [
                _v(COORDINATOR_AGENT, "BUY", 0.9),
                _v(ANALYST_AGENT, "BUY", 0.7),
                _v(CRITIC_AGENT, "BUY", 0.8),
            ]
        }
    )
    assert stats.syntheses == 1
    assert stats.majorities == 1
    assert stats.blocking_confidences == ()
    assert stats.overrides_at(_THRESHOLD) == 0


def test_critic_none_against_a_majority_is_recorded_with_its_confidence() -> None:
    stats = _summarize(
        {
            1: [
                _v(COORDINATOR_AGENT, "BUY", 0.9),
                _v(ANALYST_AGENT, "BUY", 0.7),
                _v(CRITIC_AGENT, None, 0.85),
            ]
        }
    )
    assert stats.majorities == 1
    assert stats.blocking_confidences == (Decimal("0.85"),)
    assert stats.overrides_at(_THRESHOLD) == 1
    # The whole point of keeping raw confidences: replay at a stricter bar.
    assert stats.overrides_at(0.9) == 0


def test_veto_over_a_scattered_vote_costs_no_signal() -> None:
    stats = _summarize(
        {
            1: [
                _v(COORDINATOR_AGENT, "BUY", 0.9),
                _v(ANALYST_AGENT, "SELL", 0.7),
                _v(CRITIC_AGENT, None, 0.95),
            ]
        }
    )
    assert stats.syntheses == 1
    assert stats.majorities == 0
    assert stats.blocking_confidences == ()
    assert stats.overrides_at(_THRESHOLD) == 0


def test_critic_none_without_confidence_can_never_veto() -> None:
    stats = _summarize(
        {
            1: [
                _v(COORDINATOR_AGENT, "BUY", 0.9),
                _v(ANALYST_AGENT, "BUY", 0.7),
                _v(CRITIC_AGENT, None, None),
            ]
        }
    )
    assert stats.majorities == 1
    assert stats.blocking_confidences == ()


def test_confidences_are_sorted_across_syntheses() -> None:
    majority = [_v(COORDINATOR_AGENT, "BUY", 0.9), _v(ANALYST_AGENT, "BUY", 0.7)]
    stats = _summarize(
        {
            1: [*majority, _v(CRITIC_AGENT, None, 0.95)],
            2: [*majority, _v(CRITIC_AGENT, None, 0.81)],
            3: [*majority, _v(CRITIC_AGENT, None, 0.9)],
        }
    )
    assert stats.syntheses == 3
    assert stats.majorities == 3
    assert stats.blocking_confidences == (
        Decimal("0.81"),
        Decimal("0.9"),
        Decimal("0.95"),
    )
    assert stats.overrides_at(0.8) == 3
    assert stats.overrides_at(0.9) == 2
    assert stats.overrides_at(0.95) == 1
    assert stats.override_share_at(0.9) == 2 / 3


def test_empty_sample_reports_zero_share() -> None:
    stats = _summarize({})
    assert stats.syntheses == 0
    assert stats.majorities == 0
    assert stats.override_share_at(_THRESHOLD) == 0.0


def test_report_covers_every_candidate_threshold_and_marks_the_live_one() -> None:
    majority = [_v(COORDINATOR_AGENT, "BUY", 0.9), _v(ANALYST_AGENT, "BUY", 0.7)]
    stats = _summarize(
        {
            1: [*majority, _v(CRITIC_AGENT, None, 0.95)],
            2: [*majority, _v(CRITIC_AGENT, None, 0.81)],
        }
    )
    lines = format_report(stats, configured_threshold=_THRESHOLD)
    body = "\n".join(lines)

    assert "syntheses=2" in body
    assert "majorities=2" in body
    for threshold in CANDIDATE_THRESHOLDS:
        assert f"threshold={threshold:.2f}" in body
    # Exactly one line is flagged as the threshold currently in production.
    assert sum("<- configured" in line for line in lines) == 1
    assert "threshold=0.80" in next(li for li in lines if "<- configured" in li)
