# [review:need-review] selfreview-03
# summary: the six report metric groups — the loss funnel, the decision tags,
# the stage-1/stage-2 divergence, duplicate stories, money and durations.
"""What the system did over a period, as numbers.

Six groups; the rest arrive in later slices.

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

**Stage divergence.** Stage 1 reads one article and names a direction; stage 2
reads every article of one asset in one tick and speaks for the asset. Where
the two disagree, stage-1 work was paid for and discarded. Counters alone
cannot be looked into, so this group also carries the individual cases — asset,
run, and both sides.

**Duplicate stories.** Ingestion deduplicates on `news.url_hash` alone, so
eight outlets retelling one filing enter as eight independent facts and the
consilium reads them as eight confirmations. This group measures the gap
between articles and distinguishable stories. It measures only: fixing the
deduplication is a separate ticket.

**Money.** `llm_calls` is the ledger — the filter, the classifier and every
consilium turn write a row there. `news_classifications.cost_usd` and
`asset_synthesis.cost_usd` hold copies of the same spend, and adding them in
is how a run gets billed twice, so this group reads the ledger and nothing
else.

**Speed.** A whole tick is `orchestrator_runs.finished_at - started_at`. Per
stage, the only clock the schema keeps is `latency_ms` on
`news_classifications` and `asset_synthesis` — `llm_calls` has no duration
column — so the slowest calls are read from those two tables.

Everything here is a `SELECT`. No clock is read, no row is written, and the
answer depends only on the period and the rows in it — collecting the same
period twice returns the same numbers. Every list is capped by a named
constant and says when it was cut, so one pathological period cannot push an
unbounded payload into `system_reports.metrics`.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from src.analysis.models import (
    AssetSynthesis,
    ConsiliumVerdict,
    LLMCall,
    NewsClassification,
    Signal,
)
from src.execution.enums import TradeStatus
from src.execution.models import Trade, TradeIntent
from src.news.models import News
from src.orchestrator.models import OrchestratorRun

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

# ── stage divergence ──────────────────────────────────────────────────────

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
_TRADEABLE_DIRECTIONS = frozenset({"BUY", "SELL"})

# ── duplicate stories ─────────────────────────────────────────────────────

# Two articles from the same source about the same asset published inside this
# window are treated as one story. Widening the definition of "the same event"
# is a change to this constant, never a number edited into a query.
DUPLICATE_WINDOW = timedelta(minutes=30)

MAX_DUPLICATE_CLUSTERS = 20

# The window is stored in minutes: the UI states the rule, and a reader should
# not have to divide seconds to learn what "close in time" meant.
_SECONDS_PER_MINUTE = 60

# ── money ─────────────────────────────────────────────────────────────────

COST_STAGE_FILTER = "filter"
COST_STAGE_CLASSIFIER = "classifier"
COST_STAGE_CONSILIUM = "consilium"
# Any decision tag added to the pipeline and not mapped here. Spend that is
# not recognised still has to show up in the total.
COST_STAGE_OTHER = "other"

COST_STAGES: tuple[str, ...] = (
    COST_STAGE_FILTER,
    COST_STAGE_CLASSIFIER,
    COST_STAGE_CONSILIUM,
    COST_STAGE_OTHER,
)

# `llm_calls.decision` as the pipeline stamps it, mapped onto the stage that
# produced the call. Renaming a tag in `analysis` moves its spend into
# `other`, which is visible in the report rather than silent.
_COST_STAGE_BY_DECISION: dict[str, str] = {
    "relevant": COST_STAGE_FILTER,
    "irrelevant": COST_STAGE_FILTER,
    "filter_down_fail_closed": COST_STAGE_FILTER,
    "classifier": COST_STAGE_CLASSIFIER,
    "consilium_turn": COST_STAGE_CONSILIUM,
}

MAX_COST_MODELS = 20
MAX_COST_RUNS = 50

# `llm_calls.cost_usd` is NUMERIC(10, 6); money is quantized to the same scale
# so two collections of one period produce the same string.
_MONEY_DIGITS = Decimal("0.000001")
_ZERO_MONEY = Decimal("0")

# ── speed ─────────────────────────────────────────────────────────────────

LATENCY_STAGE_CLASSIFICATION = "classification"
LATENCY_STAGE_SYNTHESIS = "synthesis"

LATENCY_STAGES: tuple[str, ...] = (
    LATENCY_STAGE_CLASSIFICATION,
    LATENCY_STAGE_SYNTHESIS,
)

MAX_SLOWEST_CALLS = 10

_MS_PER_SECOND = 1000
# Averages are rounded for the same reason percentages are.
_MS_DIGITS = 1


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


@dataclass(frozen=True, slots=True)
class DuplicateCluster:
    """Articles the period treated as separate facts about one event."""

    source: str
    asset: str
    size: int
    first_published_at: datetime
    last_published_at: datetime
    sample_title: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "asset": self.asset,
            "size": self.size,
            "first_published_at": self.first_published_at.isoformat(),
            "last_published_at": self.last_published_at.isoformat(),
            "sample_title": self.sample_title,
        }


@dataclass(frozen=True, slots=True)
class Duplicates:
    """Articles against distinguishable stories.

    `stories` counts every cluster plus every article that stands alone, so it
    never exceeds `news` and `duplicates` is exactly the difference. An article
    the classifier tied to no asset is always its own story: with no asset
    there is nothing to claim it duplicates, and the metric understates the
    problem rather than inventing one.
    """

    window_minutes: float
    news: int
    stories: int
    duplicates: int
    duplicate_pct: float | None
    clusters: tuple[DuplicateCluster, ...]
    truncated: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "window_minutes": self.window_minutes,
            "news": self.news,
            "stories": self.stories,
            "duplicates": self.duplicates,
            "duplicate_pct": self.duplicate_pct,
            "clusters": [cluster.as_dict() for cluster in self.clusters],
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class CostBucket:
    """Spend under one key — a stage, or a model."""

    key: str
    calls: int
    cost_usd: Decimal

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "calls": self.calls, "cost_usd": _money_text(self.cost_usd)}


@dataclass(frozen=True, slots=True)
class RunCost:
    """What one orchestrator run spent."""

    run_id: int
    calls: int
    cost_usd: Decimal

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "calls": self.calls,
            "cost_usd": _money_text(self.cost_usd),
        }


@dataclass(frozen=True, slots=True)
class Cost:
    """What the period cost, and what it bought.

    `unattributed_usd` is spend on `llm_calls` rows with no `run_id` — written
    before the tick stamp existed. It is inside `total_usd` but outside
    `by_run`, so the two views disagreeing is a fact the report states rather
    than an arithmetic error the reader has to find.

    The unit prices divide by the funnel's own counts, so "signal" and
    "executed" mean here exactly what they mean there. Each is `None` rather
    than zero when its denominator is empty.
    """

    total_usd: Decimal
    calls: int
    by_stage: tuple[CostBucket, ...]
    by_model: tuple[CostBucket, ...]
    by_run: tuple[RunCost, ...]
    unattributed_usd: Decimal
    per_run_usd: Decimal | None
    per_signal_usd: Decimal | None
    per_trade_usd: Decimal | None
    truncated: bool

    def stage(self, stage: str) -> Decimal:
        """Spend at one stage. Raises `KeyError` on an unknown stage."""
        for bucket in self.by_stage:
            if bucket.key == stage:
                return bucket.cost_usd
        raise KeyError(stage)

    def as_dict(self) -> dict[str, Any]:
        return {
            "total_usd": _money_text(self.total_usd),
            "calls": self.calls,
            "by_stage": [bucket.as_dict() for bucket in self.by_stage],
            "by_model": [bucket.as_dict() for bucket in self.by_model],
            "by_run": [run.as_dict() for run in self.by_run],
            "unattributed_usd": _money_text(self.unattributed_usd),
            "per_run_usd": _optional_money_text(self.per_run_usd),
            "per_signal_usd": _optional_money_text(self.per_signal_usd),
            "per_trade_usd": _optional_money_text(self.per_trade_usd),
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class StageLatency:
    """How long one stage took across the period."""

    stage: str
    calls: int
    total_ms: int
    avg_ms: float | None
    max_ms: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "calls": self.calls,
            "total_ms": self.total_ms,
            "avg_ms": self.avg_ms,
            "max_ms": self.max_ms,
        }


@dataclass(frozen=True, slots=True)
class SlowCall:
    """One call worth looking at, by the clock.

    `run_id` is set only for a synthesis: `asset_synthesis.tick_id` names the
    run outright, while a classification reaches its run only through
    `llm_calls`, which is a join this list does not need.
    """

    stage: str
    model: str
    latency_ms: int
    created_at: datetime
    run_id: int | None
    asset: str | None
    news_id: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "stage": self.stage,
            "model": self.model,
            "latency_ms": self.latency_ms,
            "created_at": self.created_at.isoformat(),
            "run_id": self.run_id,
            "asset": self.asset,
            "news_id": self.news_id,
        }


@dataclass(frozen=True, slots=True)
class Speed:
    """How long the period took, whole and by stage.

    A run still in flight when the report was collected has no end, so it is
    counted in `runs` and `unfinished_runs` and left out of every duration —
    giving it one would invent a number.
    """

    runs: int
    finished_runs: int
    unfinished_runs: int
    total_run_ms: int
    avg_run_ms: float | None
    max_run_ms: int | None
    by_stage: tuple[StageLatency, ...]
    slowest_calls: tuple[SlowCall, ...]

    def stage(self, stage: str) -> StageLatency:
        """One stage's durations. Raises `KeyError` on an unknown stage."""
        for entry in self.by_stage:
            if entry.stage == stage:
                return entry
        raise KeyError(stage)

    def as_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "finished_runs": self.finished_runs,
            "unfinished_runs": self.unfinished_runs,
            "total_run_ms": self.total_run_ms,
            "avg_run_ms": self.avg_run_ms,
            "max_run_ms": self.max_run_ms,
            "by_stage": [entry.as_dict() for entry in self.by_stage],
            "slowest_calls": [call.as_dict() for call in self.slowest_calls],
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
    divergence: Divergence
    duplicates: Duplicates
    cost: Cost
    speed: Speed

    def as_dict(self) -> dict[str, Any]:
        """JSON-safe shape stored in `system_reports.metrics`."""
        return {
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "has_data": self.has_data,
            "funnel": self.funnel.as_dict(),
            "refusals": self.refusals.as_dict(),
            "divergence": self.divergence.as_dict(),
            "duplicates": self.duplicates.as_dict(),
            "cost": self.cost.as_dict(),
            "speed": self.speed.as_dict(),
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
    divergence = await _collect_divergence(session, period_start, period_end)
    duplicates = await _collect_duplicates(session, period_start, period_end)
    # The unit prices divide by the funnel's counts rather than by counts of
    # their own: one definition of "signal", one of "executed".
    cost = await _collect_cost(
        session,
        period_start,
        period_end,
        signals=funnel.count("signals"),
        executed=funnel.count("executed"),
    )
    speed = await _collect_speed(session, period_start, period_end)
    has_data = (
        any(stage.count for stage in funnel.stages)
        or any(count for _, count in refusals.by_reason)
        or cost.calls > 0
        or speed.runs > 0
    )
    return ReportMetrics(
        period_start=period_start,
        period_end=period_end,
        has_data=has_data,
        funnel=funnel,
        refusals=refusals,
        divergence=divergence,
        duplicates=duplicates,
        cost=cost,
        speed=speed,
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


async def _collect_divergence(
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
            _direction(stage2),
            created_at,
        )
        counts = stage1.setdefault(int(synthesis_id), Counter())
        # A zero here is the outer join's filler, not a classification.
        if int(matched):
            counts[_direction(direction)] += int(matched)

    tally: Counter[str] = Counter()
    cases: list[DivergenceCase] = []
    agreed = 0
    for synthesis_id, (tick_id, asset, stage2, created_at) in syntheses.items():
        counts = stage1.get(synthesis_id, Counter())
        proposed = {name for name in counts if name in _TRADEABLE_DIRECTIONS}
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
    if stage2 not in _TRADEABLE_DIRECTIONS:
        # Nothing tradeable on either side is agreement, not a dropped case.
        return DIVERGENCE_DROPPED if proposed else None
    return DIVERGENCE_FLIPPED if proposed else DIVERGENCE_INVENTED


def _direction(value: str | None) -> str:
    """A missing direction and an explicit NONE mean the same thing."""
    return value or DIRECTION_NONE


def _ordered_counts(counts: Counter[str]) -> tuple[tuple[str, int], ...]:
    """Loudest direction first, ties broken by name so the order is fixed."""
    return tuple(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


async def _collect_duplicates(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Duplicates:
    """Fold the period's articles into stories and report the difference.

    The folding happens here rather than in SQL for one reason: the threshold
    has to be a constant this module owns, not a number written into a query.
    Articles are ordered by publication time in the database, so each group is
    walked once and every article is measured against the article that opened
    its cluster — never against its predecessor, which would let a slow drip
    of retellings chain into one arbitrarily long story.
    """
    rows = await session.execute(
        select(
            News.id,
            News.source,
            News.published_at,
            News.title,
            NewsClassification.asset,
        )
        .select_from(News)
        .outerjoin(NewsClassification, NewsClassification.news_id == News.id)
        .where(News.fetched_at >= period_start, News.fetched_at < period_end)
        .order_by(News.published_at.asc(), News.id.asc())
    )

    grouped: dict[tuple[str, str], list[tuple[datetime, str]]] = {}
    news_total = 0
    stories = 0
    for _news_id, source, published_at, title, asset in rows:
        news_total += 1
        if asset is None:
            # No asset, no claim of duplication.
            stories += 1
            continue
        grouped.setdefault((str(source), str(asset)), []).append((published_at, str(title)))

    clusters: list[DuplicateCluster] = []
    for (source, asset), articles in grouped.items():
        for cluster in _cluster_by_window(articles):
            stories += 1
            if len(cluster) < 2:
                continue
            clusters.append(
                DuplicateCluster(
                    source=source,
                    asset=asset,
                    size=len(cluster),
                    first_published_at=cluster[0][0],
                    last_published_at=cluster[-1][0],
                    sample_title=cluster[0][1],
                )
            )

    clusters.sort(
        key=lambda entry: (-entry.size, entry.first_published_at, entry.source, entry.asset)
    )
    duplicates = news_total - stories
    return Duplicates(
        window_minutes=DUPLICATE_WINDOW.total_seconds() / _SECONDS_PER_MINUTE,
        news=news_total,
        stories=stories,
        duplicates=duplicates,
        duplicate_pct=_share(duplicates, news_total or None),
        clusters=tuple(clusters[:MAX_DUPLICATE_CLUSTERS]),
        truncated=len(clusters) > MAX_DUPLICATE_CLUSTERS,
    )


def _cluster_by_window(
    articles: list[tuple[datetime, str]],
) -> list[list[tuple[datetime, str]]]:
    """Split one (source, asset) group into clusters of `DUPLICATE_WINDOW`."""
    clusters: list[list[tuple[datetime, str]]] = []
    for article in articles:
        if clusters and article[0] - clusters[-1][0][0] <= DUPLICATE_WINDOW:
            clusters[-1].append(article)
        else:
            clusters.append([article])
    return clusters


async def _collect_cost(
    session: AsyncSession,
    period_start: datetime,
    period_end: datetime,
    *,
    signals: int,
    executed: int,
) -> Cost:
    """Split the period's `llm_calls` spend by stage, by model and by run.

    One `GROUP BY` over the three keys at once: the distinct combinations are
    a handful even over a week, and three separate aggregations could disagree
    about the total if a row landed between them.
    """
    rows = await session.execute(
        select(
            LLMCall.decision,
            LLMCall.model,
            LLMCall.run_id,
            func.coalesce(func.sum(LLMCall.cost_usd), _ZERO_MONEY),
            func.count(),
        )
        .where(LLMCall.created_at >= period_start, LLMCall.created_at < period_end)
        .group_by(LLMCall.decision, LLMCall.model, LLMCall.run_id)
    )

    by_stage: dict[str, tuple[int, Decimal]] = {
        stage: (0, _ZERO_MONEY) for stage in COST_STAGES
    }
    by_model: dict[str, tuple[int, Decimal]] = {}
    by_run: dict[int, tuple[int, Decimal]] = {}
    total = _ZERO_MONEY
    calls = 0
    unattributed = _ZERO_MONEY
    for decision, model, run_id, spend, count in rows:
        cost = Decimal(spend)
        calls += int(count)
        total += cost
        stage = _COST_STAGE_BY_DECISION.get(str(decision), COST_STAGE_OTHER)
        by_stage[stage] = _add(by_stage[stage], int(count), cost)
        by_model[str(model)] = _add(
            by_model.get(str(model), (0, _ZERO_MONEY)), int(count), cost
        )
        if run_id is None:
            unattributed += cost
            continue
        by_run[int(run_id)] = _add(by_run.get(int(run_id), (0, _ZERO_MONEY)), int(count), cost)

    models = sorted(by_model.items(), key=lambda item: (-item[1][1], item[0]))
    runs = sorted(by_run.items(), key=lambda item: (-item[1][1], item[0]))
    return Cost(
        total_usd=_money(total),
        calls=calls,
        by_stage=tuple(
            CostBucket(key=stage, calls=by_stage[stage][0], cost_usd=_money(by_stage[stage][1]))
            for stage in COST_STAGES
        ),
        by_model=tuple(
            CostBucket(key=model, calls=count, cost_usd=_money(cost))
            for model, (count, cost) in models[:MAX_COST_MODELS]
        ),
        by_run=tuple(
            RunCost(run_id=run_id, calls=count, cost_usd=_money(cost))
            for run_id, (count, cost) in runs[:MAX_COST_RUNS]
        ),
        unattributed_usd=_money(unattributed),
        per_run_usd=_per_unit(total, len(by_run)),
        per_signal_usd=_per_unit(total, signals),
        per_trade_usd=_per_unit(total, executed),
        truncated=len(models) > MAX_COST_MODELS or len(runs) > MAX_COST_RUNS,
    )


def _add(bucket: tuple[int, Decimal], calls: int, cost: Decimal) -> tuple[int, Decimal]:
    return bucket[0] + calls, bucket[1] + cost


def _money(value: Decimal) -> Decimal:
    """Money at the scale the ledger column stores it."""
    return value.quantize(_MONEY_DIGITS, rounding=ROUND_HALF_UP)


def _money_text(value: Decimal) -> str:
    """JSONB has no decimal type; money travels as text and is never a float."""
    return str(_money(value))


def _optional_money_text(value: Decimal | None) -> str | None:
    return None if value is None else _money_text(value)


def _per_unit(total: Decimal, units: int) -> Decimal | None:
    """Price of one unit, or `None` when there were none to divide by."""
    return None if units <= 0 else _money(total / units)


async def _collect_speed(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Speed:
    """Durations for the period: whole runs, then the stages that time themselves."""
    elapsed = func.extract("epoch", OrchestratorRun.finished_at - OrchestratorRun.started_at)
    runs, finished, total_seconds, max_seconds = (
        await session.execute(
            select(
                func.count(),
                func.count(OrchestratorRun.finished_at),
                func.coalesce(func.sum(elapsed), 0),
                func.max(elapsed),
            ).where(
                OrchestratorRun.started_at >= period_start,
                OrchestratorRun.started_at < period_end,
            )
        )
    ).one()

    total_run_ms = _to_ms(total_seconds) or 0
    stages = [
        await _stage_latency(
            session,
            LATENCY_STAGE_CLASSIFICATION,
            NewsClassification.latency_ms,
            NewsClassification.created_at,
            period_start,
            period_end,
        ),
        await _stage_latency(
            session,
            LATENCY_STAGE_SYNTHESIS,
            AssetSynthesis.latency_ms,
            AssetSynthesis.created_at,
            period_start,
            period_end,
        ),
    ]
    return Speed(
        runs=int(runs),
        finished_runs=int(finished),
        unfinished_runs=int(runs) - int(finished),
        total_run_ms=total_run_ms,
        avg_run_ms=_average(total_run_ms, int(finished)),
        max_run_ms=_to_ms(max_seconds),
        by_stage=tuple(stages),
        slowest_calls=await _slowest_calls(session, period_start, period_end),
    )


async def _stage_latency(
    session: AsyncSession,
    stage: str,
    latency: Mapped[int],
    timestamp: Mapped[datetime],
    period_start: datetime,
    period_end: datetime,
) -> StageLatency:
    calls, total, worst = (
        await session.execute(
            select(func.count(), func.coalesce(func.sum(latency), 0), func.max(latency)).where(
                timestamp >= period_start, timestamp < period_end
            )
        )
    ).one()
    return StageLatency(
        stage=stage,
        calls=int(calls),
        total_ms=int(total),
        avg_ms=_average(int(total), int(calls)),
        max_ms=None if worst is None else int(worst),
    )


async def _slowest_calls(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[SlowCall, ...]:
    """The worst latencies of the period, across both stages that record one.

    Each table is asked for its own worst `MAX_SLOWEST_CALLS` and the two lists
    are merged here — a UNION would have to reconcile two different sets of
    identifying columns to answer the same question.
    """
    classifications = await session.execute(
        select(
            NewsClassification.id,
            NewsClassification.news_id,
            NewsClassification.asset,
            NewsClassification.model,
            NewsClassification.latency_ms,
            NewsClassification.created_at,
        )
        .where(
            NewsClassification.created_at >= period_start,
            NewsClassification.created_at < period_end,
        )
        .order_by(NewsClassification.latency_ms.desc(), NewsClassification.id.asc())
        .limit(MAX_SLOWEST_CALLS)
    )
    syntheses = await session.execute(
        select(
            AssetSynthesis.id,
            AssetSynthesis.tick_id,
            AssetSynthesis.asset,
            AssetSynthesis.model,
            AssetSynthesis.latency_ms,
            AssetSynthesis.created_at,
        )
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
        )
        .order_by(AssetSynthesis.latency_ms.desc(), AssetSynthesis.id.asc())
        .limit(MAX_SLOWEST_CALLS)
    )

    ranked: list[tuple[int, str, int, SlowCall]] = []
    for row_id, news_id, asset, model, latency_ms, created_at in classifications:
        call = SlowCall(
            stage=LATENCY_STAGE_CLASSIFICATION,
            model=str(model),
            latency_ms=int(latency_ms),
            created_at=created_at,
            run_id=None,
            asset=None if asset is None else str(asset),
            news_id=int(news_id),
        )
        ranked.append((-int(latency_ms), LATENCY_STAGE_CLASSIFICATION, int(row_id), call))
    for row_id, tick_id, asset, model, latency_ms, created_at in syntheses:
        call = SlowCall(
            stage=LATENCY_STAGE_SYNTHESIS,
            model=str(model),
            latency_ms=int(latency_ms),
            created_at=created_at,
            run_id=int(tick_id),
            asset=str(asset),
            news_id=None,
        )
        ranked.append((-int(latency_ms), LATENCY_STAGE_SYNTHESIS, int(row_id), call))

    ranked.sort(key=lambda entry: entry[:3])
    return tuple(entry[3] for entry in ranked[:MAX_SLOWEST_CALLS])


def _to_ms(seconds: Any) -> int | None:
    """Postgres reports an interval in seconds; the report speaks milliseconds."""
    return None if seconds is None else round(float(seconds) * _MS_PER_SECOND)


def _average(total: int, count: int) -> float | None:
    """Mean, or `None` when there was nothing to average."""
    return None if count == 0 else round(total / count, _MS_DIGITS)
