# [review:need-review] run11-07-veto-calibration
# summary: count how many agreeing majorities the critic veto turns into NONE,
# and replay that sample at any candidate veto threshold.
"""Veto calibration over persisted consilium verdicts (run11-07).

`aggregate()` lets one critic NONE override two agreeing analysts. That rule
was never measured, so `CONSILIUM_VETO_THRESHOLD` was a guess. This module
answers the two questions a threshold choice needs:

  * how many syntheses reached a directional majority at all;
  * of those, how many a critic NONE stood against — and at what confidence.

Confidences are kept raw rather than compared against a threshold up front, so
one pass over the history can be replayed at 0.8 / 0.9 / 0.95 without re-reading
the database.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal

from src.analysis.consilium.aggregator import aggregate
from src.analysis.consilium.schemas import Verdict

# A threshold no confidence in [0, 1] can reach: makes `aggregate()` report the
# majority that *would* have stood had the veto not fired.
_VETO_DISABLED = 2.0

# Thresholds the report prices out; 0.8 is the historical default, the rest are
# the calibration range the ticket asks about.
CANDIDATE_THRESHOLDS: tuple[float, ...] = (0.80, 0.85, 0.90, 0.95)

# The configured threshold arrives as a float from env; compare with a tolerance
# rather than `==` so 0.9 vs 0.90 still marks the same row.
_THRESHOLD_MATCH_EPSILON = 1e-9


@dataclass(frozen=True)
class VetoStats:
    """Veto pressure measured over a sample of syntheses.

    `blocking_confidences` holds, sorted ascending, the confidence of every
    critic NONE vote cast against a synthesis that had a directional majority —
    one entry per killed signal, independent of any threshold.
    """

    syntheses: int
    majorities: int
    blocking_confidences: tuple[Decimal, ...]

    def overrides_at(self, threshold: float) -> int:
        """Signals the veto would kill if the threshold were `threshold`."""
        return sum(1 for c in self.blocking_confidences if float(c) >= threshold)

    def override_share_at(self, threshold: float) -> float:
        """Killed share of the majorities the consilium actually reached."""
        if self.majorities == 0:
            return 0.0
        return self.overrides_at(threshold) / self.majorities


def summarize_veto(
    verdicts_by_synthesis: Mapping[int, Sequence[Verdict]],
    *,
    critic_agent: str,
) -> VetoStats:
    """Summarise veto pressure over verdicts grouped by synthesis id."""
    majorities = 0
    blocking: list[Decimal] = []

    for verdicts in verdicts_by_synthesis.values():
        without_veto = aggregate(
            verdicts, critic_agent=critic_agent, veto_threshold=_VETO_DISABLED
        )
        if without_veto.direction is None:
            continue
        majorities += 1
        for verdict in verdicts:
            if (
                verdict.agent == critic_agent
                and verdict.direction is None
                and verdict.confidence is not None
            ):
                blocking.append(verdict.confidence)

    return VetoStats(
        syntheses=len(verdicts_by_synthesis),
        majorities=majorities,
        blocking_confidences=tuple(sorted(blocking)),
    )


def format_report(stats: VetoStats, *, configured_threshold: float) -> list[str]:
    """Render the sample as one line per candidate threshold, for the CLI.

    The line matching the threshold currently in production is marked, so the
    cost of moving the knob is read off the same table.
    """
    lines = [
        f"syntheses={stats.syntheses} majorities={stats.majorities}"
        f" critic-none-vs-majority={len(stats.blocking_confidences)}"
    ]
    for threshold in CANDIDATE_THRESHOLDS:
        marker = (
            " <- configured"
            if abs(threshold - configured_threshold) < _THRESHOLD_MATCH_EPSILON
            else ""
        )
        lines.append(
            f"threshold={threshold:.2f}"
            f" killed_signals={stats.overrides_at(threshold)}"
            f" share_of_majorities={stats.override_share_at(threshold):.1%}"
            f"{marker}"
        )
    return lines
