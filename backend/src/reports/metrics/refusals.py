# [review:need-review] selfreview-04
# summary: decision tags — the aggregator's reason per synthesis, read out of
# raw_response, plus the independent count of seats that raised a veto.
"""Why the consilium decided what it decided.

The aggregation rule tags every verdict — `veto`, `scatter`, `no_votes`,
`prices_missing`, `unanimous`, `majority`. The tag is not a column: the
moderator writes it into `asset_synthesis.raw_response` under the key
`decision` (ADR-0026), and that is where these counters read it from. A
synthesis written by the single-agent synthesizer carries no such key and is
counted as `unrecorded`, so the counters always add up to the number of
syntheses in the period.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import AssetSynthesis, ConsiliumVerdict

# Decision tags `analysis.consilium.aggregator.aggregate()` can return. The
# order is fixed so the stored JSON and the UI table never reshuffle.
REFUSAL_REASONS: tuple[str, ...] = (
    "veto",
    "scatter",
    "no_votes",
    "prices_missing",
    "unanimous",
    "majority",
)

# Bucket for a synthesis whose `raw_response` carries no `decision` key —
# the single-agent synthesizer, and rows written before the consilium existed.
UNRECORDED_REASON = "unrecorded"

# JSONB key the moderator stores the aggregator tag under.
_DECISION_KEY = "decision"


@dataclass(frozen=True, slots=True)
class Refusals:
    """Decision-tag counters for the period.

    `by_reason` always carries every tag, zeros included, in a fixed order.
    `veto_verdicts` counts the individual seats that raised a veto, read from
    `consilium_verdicts` — a second, independent view of the same event, which
    is what makes a disagreement between the two numbers visible instead of
    silent.
    """

    by_reason: tuple[tuple[str, int], ...]
    veto_verdicts: int

    def count(self, reason: str) -> int:
        """Syntheses tagged with one reason. Raises `KeyError` if unknown."""
        for tag, value in self.by_reason:
            if tag == reason:
                return value
        raise KeyError(reason)

    def as_dict(self) -> dict[str, Any]:
        return {
            "by_reason": [{"reason": tag, "count": value} for tag, value in self.by_reason],
            "veto_verdicts": self.veto_verdicts,
        }


async def collect_refusals(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Refusals:
    tag = AssetSynthesis.raw_response[_DECISION_KEY].astext
    rows = await session.execute(
        select(tag, func.count())
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
        )
        .group_by(tag)
    )
    # A NULL tag is a synthesis without the key; anything unrecognised (a tag
    # added to the aggregator but not here) joins it rather than disappearing.
    tallied: dict[str, int] = dict.fromkeys(REFUSAL_REASONS, 0)
    tallied[UNRECORDED_REASON] = 0
    for reason, count in rows:
        key = reason if reason in tallied else UNRECORDED_REASON
        tallied[key] += int(count)

    veto_verdicts = await session.execute(
        select(func.count())
        .select_from(ConsiliumVerdict)
        .join(AssetSynthesis, AssetSynthesis.id == ConsiliumVerdict.synthesis_id)
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
            ConsiliumVerdict.has_veto.is_(True),
        )
    )
    return Refusals(
        by_reason=tuple(
            (reason, tallied[reason]) for reason in (*REFUSAL_REASONS, UNRECORDED_REASON)
        ),
        veto_verdicts=int(veto_verdicts.scalar_one()),
    )
