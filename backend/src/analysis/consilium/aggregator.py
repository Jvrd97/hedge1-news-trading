"""Deterministic consilium aggregation rule (consilium-04).

Turns the three structured verdicts into one decision:
  * critic veto — a critic verdict of NONE at confidence >= threshold forces
    NONE regardless of the majority
  * majority — a direction with the strict plurality and at least 2 votes wins;
    confidence is the mean of the agreeing verdicts
  * scatter / split — no qualifying majority -> NONE

The same rule degrades cleanly to a 2-agent consilium: a 2/2 unanimous vote
clears the "at least 2 votes and strictly greater than the opposing count"
bar; a 1/1 split does not.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from src.analysis.consilium.schemas import Verdict

# A direction must collect at least this many votes to win — keeps a lone
# voice from carrying the consilium and makes a 2/2 degraded vote unanimous.
_MIN_WINNING_VOTES = 2


@dataclass(frozen=True)
class AggregatedDecision:
    """Outcome of the aggregation rule.

    `direction is None` means no trade (veto, scatter, or split). `confidence`
    is the mean of the agreeing verdicts on a win, else None. `majority_agents`
    lists the agents whose vote formed the win (empty on NONE). `reason` is a
    short tag for logs/UI: "veto" | "unanimous" | "majority" |
    "no_votes" (every seat abstained) | "scatter" (votes cast, no majority) |
    "prices_missing" (majority reached, coordinator returned no levels).
    """

    direction: str | None
    confidence: Decimal | None
    has_veto: bool
    majority_agents: list[str]
    reason: str


def aggregate(
    verdicts: Sequence[Verdict],
    *,
    critic_agent: str,
    veto_threshold: float,
) -> AggregatedDecision:
    """Apply the majority + critic-veto rule to the final verdicts."""
    # 1. Critic veto takes precedence over any majority.
    for verdict in verdicts:
        if (
            verdict.agent == critic_agent
            and verdict.direction is None
            and verdict.confidence is not None
            and float(verdict.confidence) >= veto_threshold
        ):
            return AggregatedDecision(
                direction=None,
                confidence=None,
                has_veto=True,
                majority_agents=[],
                reason="veto",
            )

    # 2. Tally directional votes (NONE/abstain verdicts do not count).
    counts: dict[str, list[Verdict]] = {}
    for verdict in verdicts:
        if verdict.direction in ("BUY", "SELL"):
            counts.setdefault(verdict.direction, []).append(verdict)

    if not counts:
        # Nobody named a direction: every seat abstained.
        return _none("no_votes")

    ranked = sorted(counts.items(), key=lambda kv: len(kv[1]), reverse=True)
    top_direction, top_verdicts = ranked[0]
    top_count = len(top_verdicts)
    runner_up_count = len(ranked[1][1]) if len(ranked) > 1 else 0

    if top_count < _MIN_WINNING_VOTES or top_count <= runner_up_count:
        # Votes were cast but did not converge — a tie, or a lone dissenter
        # short of the winning threshold. Distinct from "no_votes": here the
        # seats disagreed, which is worth telling apart when tuning the rule.
        return _none("scatter")

    confidences = [
        v.confidence for v in top_verdicts if v.confidence is not None
    ]
    mean_confidence = (
        sum(confidences, start=Decimal("0")) / Decimal(len(confidences))
        if confidences
        else None
    )
    reason = "unanimous" if runner_up_count == 0 and top_count == len(
        [v for v in verdicts if v.direction in ("BUY", "SELL")]
    ) else "majority"
    return AggregatedDecision(
        direction=top_direction,
        confidence=mean_confidence,
        has_veto=False,
        majority_agents=[v.agent for v in top_verdicts],
        reason=reason,
    )


def _none(reason: str) -> AggregatedDecision:
    return AggregatedDecision(
        direction=None,
        confidence=None,
        has_veto=False,
        majority_agents=[],
        reason=reason,
    )
