# [review:need-review] selfreview-04
# summary: the loss funnel — six stages counted in their own tables, and the
# share of each that survived into the next.
"""Where the pipeline spent work and got nothing.

Six stages, each counted in its own table, each narrowed by the same half-open
window. The interesting number is not any single stage but the drop between
two neighbours.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import AssetSynthesis, NewsClassification, Signal
from src.execution.enums import TradeStatus
from src.execution.models import Trade, TradeIntent
from src.news.models import News
from src.reports.metrics.common import count_in_period, share

# The funnel, in order. Each stage is a strict narrowing of the one before it:
# an article that never reached a classification cannot have produced a trade.
FUNNEL_STAGES: tuple[str, ...] = (
    "news",
    "relevant",
    "syntheses",
    "signals",
    "intents",
    "executed",
)


@dataclass(frozen=True, slots=True)
class FunnelStage:
    """One stage of the funnel.

    `kept_pct` is the share of the *previous* stage that survived into this
    one. It is `None` on the first stage, which has nothing to be a share of,
    and on any stage whose predecessor is empty — a share of nothing is not a
    number, and reporting it as 0% would read as a loss that never happened.
    """

    stage: str
    count: int
    kept_pct: float | None


@dataclass(frozen=True, slots=True)
class Funnel:
    stages: tuple[FunnelStage, ...]

    def count(self, stage: str) -> int:
        """Rows at one named stage. Raises `KeyError` on an unknown stage."""
        for entry in self.stages:
            if entry.stage == stage:
                return entry.count
        raise KeyError(stage)

    def as_dict(self) -> list[dict[str, Any]]:
        return [
            {"stage": s.stage, "count": s.count, "kept_pct": s.kept_pct}
            for s in self.stages
        ]


async def collect_funnel(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Funnel:
    counts = [
        int((await session.execute(query)).scalar_one())
        for query in _funnel_queries(period_start, period_end)
    ]
    stages: list[FunnelStage] = []
    previous: int | None = None
    for stage, count in zip(FUNNEL_STAGES, counts, strict=True):
        stages.append(FunnelStage(stage=stage, count=count, kept_pct=share(count, previous)))
        previous = count
    return Funnel(stages=tuple(stages))


def _funnel_queries(
    period_start: datetime, period_end: datetime
) -> tuple[Select[tuple[int]], ...]:
    """One count per stage, in `FUNNEL_STAGES` order.

    The timestamp differs per stage on purpose: an article belongs to the
    period it was *fetched* in, while every later row belongs to the period it
    was created in. A trade counts as executed only once the broker confirmed
    it — a rejected order is the loss between "intent" and "executed", not an
    execution.
    """
    return (
        count_in_period(News, News.fetched_at, period_start, period_end),
        count_in_period(
            NewsClassification,
            NewsClassification.created_at,
            period_start,
            period_end,
            NewsClassification.asset.is_not(None),
        ),
        count_in_period(AssetSynthesis, AssetSynthesis.created_at, period_start, period_end),
        count_in_period(Signal, Signal.created_at, period_start, period_end),
        count_in_period(TradeIntent, TradeIntent.created_at, period_start, period_end),
        count_in_period(
            Trade,
            Trade.created_at,
            period_start,
            period_end,
            Trade.status == TradeStatus.CONFIRMED,
        ),
    )
