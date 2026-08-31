# [review:need-review] selfreview-04
# summary: stage-1 against stage-2 — dropped, invented and flipped directions,
# with the individual cases a counter cannot be looked into.
"""Where the two analysis stages contradicted each other.

Stage 1 reads one article and names a direction; stage 2 reads every article
of one asset in one tick and speaks for the asset. Where the two disagree,
stage-1 work was paid for and discarded. Counters alone cannot be looked into,
so this group also carries the individual cases — asset, run, and both sides.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import AssetSynthesis, LLMCall, NewsClassification

# Stage 2 refused a direction stage 1 had proposed for the asset.
DIVERGENCE_DROPPED = "dropped"
# Stage 2 traded on a direction no stage-1 verdict of that asset carried.
DIVERGENCE_INVENTED = "invented"
# Both stages named a tradeable direction, and they are not the same one.
DIVERGENCE_FLIPPED = "flipped"

# Fixed order, so the stored JSON and the UI table never reshuffle.
DIVERGENCE_KINDS: tuple[str, ...] = (
    DIVERGENCE_DROPPED,
    DIVERGENCE_INVENTED,
    DIVERGENCE_FLIPPED,
)

# How many individual cases travel in the report. A counter cannot be looked
# into, so the cases matter; an unbounded list inside a JSONB column does not.
MAX_DIVERGENCE_CASES = 50

# What both stages write into their `direction` column.
DIRECTION_NONE = "NONE"
TRADEABLE_DIRECTIONS = frozenset({"BUY", "SELL"})


@dataclass(frozen=True, slots=True)
class DivergenceCase:
    """One asset in one run where the two stages disagreed.

    `stage1` is every direction the classifications of that asset carried in
    that run, with how many articles carried it; `stage2` is what the synthesis
    concluded. Both sides travel because the number worth acting on is not
    "seven disagreements" but "US500 in run 17: two BUYs became NONE".
    """

    kind: str
    run_id: int
    asset: str
    synthesis_id: int
    stage1: tuple[tuple[str, int], ...]
    stage2: str
    created_at: datetime

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "run_id": self.run_id,
            "asset": self.asset,
            "synthesis_id": self.synthesis_id,
            "stage1": [
                {"direction": direction, "count": count} for direction, count in self.stage1
            ],
            "stage2": self.stage2,
            "created_at": self.created_at.isoformat(),
        }


@dataclass(frozen=True, slots=True)
class Divergence:
    """How often the two analysis stages contradicted each other.

    `compared` counts every synthesis in the period, so `agreed` plus the
    kinds always add back up to it — a disagreement cannot be lost between the
    buckets. `truncated` says the case list was cut at `MAX_DIVERGENCE_CASES`,
    not that the counters were.
    """

    compared: int
    agreed: int
    by_kind: tuple[tuple[str, int], ...]
    cases: tuple[DivergenceCase, ...]
    truncated: bool

    def count(self, kind: str) -> int:
        """Cases of one kind. Raises `KeyError` on an unknown kind."""
        for name, value in self.by_kind:
            if name == kind:
                return value
        raise KeyError(kind)

    def as_dict(self) -> dict[str, Any]:
        return {
            "compared": self.compared,
            "agreed": self.agreed,
            "by_kind": [{"kind": kind, "count": count} for kind, count in self.by_kind],
            "cases": [case.as_dict() for case in self.cases],
            "truncated": self.truncated,
        }


async def collect_divergence(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Divergence:
    """Compare every synthesis in the period against its own stage-1 verdicts.

    The two stages have no direct key between them: a classification knows its
    article, a synthesis knows its tick. `llm_calls` is what ties an article to
    the tick that read it, which is the same join `analysis.repo` already uses
    to rebuild a chain. One row comes back per (synthesis, stage-1 direction);
    the outer joins keep syntheses whose assets no classification ever named,
    where a stage-2 direction is an invention rather than a disagreement.
    """
    stage1_direction = NewsClassification.direction
    rows = await session.execute(
        select(
            AssetSynthesis.id,
            AssetSynthesis.tick_id,
            AssetSynthesis.asset,
            AssetSynthesis.direction,
            AssetSynthesis.created_at,
            stage1_direction,
            func.count(NewsClassification.id.distinct()),
        )
        .select_from(AssetSynthesis)
        .outerjoin(LLMCall, LLMCall.run_id == AssetSynthesis.tick_id)
        .outerjoin(
            NewsClassification,
            (NewsClassification.news_id == LLMCall.news_id)
            & (NewsClassification.asset == AssetSynthesis.asset),
        )
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
        )
        .group_by(AssetSynthesis.id, stage1_direction)
    )

    syntheses: dict[int, tuple[int, str, str, datetime]] = {}
    stage1: dict[int, Counter[str]] = {}
    for synthesis_id, tick_id, asset, stage2, created_at, direction, matched in rows:
        syntheses[int(synthesis_id)] = (
            int(tick_id),
            str(asset),
            normalize_direction(stage2),
            created_at,
        )
        counts = stage1.setdefault(int(synthesis_id), Counter())
        # A zero here is the outer join's filler, not a classification.
        if int(matched):
            counts[normalize_direction(direction)] += int(matched)

    tally: Counter[str] = Counter()
    cases: list[DivergenceCase] = []
    agreed = 0
    for synthesis_id, (tick_id, asset, stage2, created_at) in syntheses.items():
        counts = stage1.get(synthesis_id, Counter())
        proposed = {name for name in counts if name in TRADEABLE_DIRECTIONS}
        kind = _divergence_kind(stage2, proposed)
        if kind is None:
            agreed += 1
            continue
        tally[kind] += 1
        cases.append(
            DivergenceCase(
                kind=kind,
                run_id=tick_id,
                asset=asset,
                synthesis_id=synthesis_id,
                stage1=_ordered_counts(counts),
                stage2=stage2,
                created_at=created_at,
            )
        )

    cases.sort(key=lambda case: (case.created_at, case.synthesis_id))
    return Divergence(
        compared=len(syntheses),
        agreed=agreed,
        by_kind=tuple((kind, tally[kind]) for kind in DIVERGENCE_KINDS),
        cases=tuple(cases[:MAX_DIVERGENCE_CASES]),
        truncated=len(cases) > MAX_DIVERGENCE_CASES,
    )


def _divergence_kind(stage2: str, proposed: set[str]) -> str | None:
    """Which disagreement this is, or `None` when the stages agree."""
    if stage2 in proposed:
        return None
    if stage2 not in TRADEABLE_DIRECTIONS:
        # Nothing tradeable on either side is agreement, not a dropped case.
        return DIVERGENCE_DROPPED if proposed else None
    return DIVERGENCE_FLIPPED if proposed else DIVERGENCE_INVENTED


def normalize_direction(value: str | None) -> str:
    """A missing direction and an explicit NONE mean the same thing."""
    return value or DIRECTION_NONE


def _ordered_counts(counts: Counter[str]) -> tuple[tuple[str, int], ...]:
    """Loudest direction first, ties broken by name so the order is fixed."""
    return tuple(sorted(counts.items(), key=lambda item: (-item[1], item[0])))
