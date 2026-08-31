# [review:need-review] selfreview-02
# summary: the first two report metric groups — the loss funnel across the six
# pipeline tables and the counters for the consilium's decision tags.
"""What the system did over a period, as numbers.

Two groups so far; the remaining seven arrive in later slices.

**The loss funnel.** Six stages, each counted in its own table, each narrowed
by the same half-open window `[period_start, period_end)`. The interesting
number is not any single stage but the drop between two: that is where the
system spent work and got nothing.

**Decision reasons.** The consilium's aggregation rule tags every verdict —
`veto`, `scatter`, `no_votes`, `prices_missing`, `unanimous`, `majority`. The
tag is not a column: the moderator writes it into
`asset_synthesis.raw_response` under the key `decision` (ADR-0026), and that
is where these counters read it from. A synthesis written by the single-agent
synthesizer carries no such key and is counted as `unrecorded`, so the
counters always add up to the number of syntheses in the period.

Everything here is a `SELECT`. No clock is read, no row is written, and the
answer depends only on the period and the rows in it — collecting the same
period twice returns the same numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from src.analysis.models import AssetSynthesis, ConsiliumVerdict, NewsClassification, Signal
from src.execution.enums import TradeStatus
from src.execution.models import Trade, TradeIntent
from src.news.models import News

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

# Percentages are rounded so the stored JSON of one period is one value, not a
# float that shifts in its last digit between two equal collections.
_PCT_DIGITS = 2
_PCT_SCALE = 100.0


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


@dataclass(frozen=True, slots=True)
class ReportMetrics:
    """Everything one report says in numbers.

    `has_data` is the honest answer to a quiet period: the report exists, the
    counters are zero, and the reader is told the period was empty rather than
    left to guess whether the pipeline broke.
    """

    period_start: datetime
    period_end: datetime
    has_data: bool
    funnel: Funnel
    refusals: Refusals

    def as_dict(self) -> dict[str, Any]:
        """JSON-safe shape stored in `system_reports.metrics`."""
        return {
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "has_data": self.has_data,
            "funnel": self.funnel.as_dict(),
            "refusals": self.refusals.as_dict(),
        }


async def collect_metrics(
    session: AsyncSession,
    *,
    period_start: datetime,
    period_end: datetime,
) -> ReportMetrics:
    """Every metric for `[period_start, period_end)`."""
    funnel = await _collect_funnel(session, period_start, period_end)
    refusals = await _collect_refusals(session, period_start, period_end)
    has_data = any(stage.count for stage in funnel.stages) or any(
        count for _, count in refusals.by_reason
    )
    return ReportMetrics(
        period_start=period_start,
        period_end=period_end,
        has_data=has_data,
        funnel=funnel,
        refusals=refusals,
    )


async def _collect_funnel(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Funnel:
    counts = [
        int((await session.execute(query)).scalar_one())
        for query in _funnel_queries(period_start, period_end)
    ]
    stages: list[FunnelStage] = []
    previous: int | None = None
    for stage, count in zip(FUNNEL_STAGES, counts, strict=True):
        stages.append(FunnelStage(stage=stage, count=count, kept_pct=_share(count, previous)))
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
        _count(News, News.fetched_at, period_start, period_end),
        _count(
            NewsClassification,
            NewsClassification.created_at,
            period_start,
            period_end,
            NewsClassification.asset.is_not(None),
        ),
        _count(AssetSynthesis, AssetSynthesis.created_at, period_start, period_end),
        _count(Signal, Signal.created_at, period_start, period_end),
        _count(TradeIntent, TradeIntent.created_at, period_start, period_end),
        _count(
            Trade,
            Trade.created_at,
            period_start,
            period_end,
            Trade.status == TradeStatus.CONFIRMED,
        ),
    )


def _count(
    entity: type[Any],
    timestamp: Mapped[datetime],
    period_start: datetime,
    period_end: datetime,
    *extra: ColumnElement[bool],
) -> Select[tuple[int]]:
    """Rows of `entity` whose `timestamp` falls in the half-open period."""
    return (
        select(func.count())
        .select_from(entity)
        .where(timestamp >= period_start, timestamp < period_end, *extra)
    )


def _share(count: int, previous: int | None) -> float | None:
    if previous is None or previous == 0:
        return None
    return round(count * _PCT_SCALE / previous, _PCT_DIGITS)


async def _collect_refusals(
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
