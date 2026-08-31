# [review:need-review] selfreview-04
# summary: how long the period took — whole runs from orchestrator_runs, the
# two stages that keep a clock, and the slowest individual calls.
"""How long the period took, whole and by stage.

A whole tick is `orchestrator_runs.finished_at - started_at`. Per stage, the
only clock the schema keeps is `latency_ms` on `news_classifications` and
`asset_synthesis` — `llm_calls` has no duration column — so the slowest calls
are read from those two tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped

from src.analysis.models import AssetSynthesis, NewsClassification
from src.orchestrator.models import OrchestratorRun
from src.reports.metrics.common import average, to_ms

LATENCY_STAGE_CLASSIFICATION = "classification"
LATENCY_STAGE_SYNTHESIS = "synthesis"

LATENCY_STAGES: tuple[str, ...] = (
    LATENCY_STAGE_CLASSIFICATION,
    LATENCY_STAGE_SYNTHESIS,
)

MAX_SLOWEST_CALLS = 10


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


async def collect_speed(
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

    total_run_ms = to_ms(total_seconds) or 0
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
        avg_run_ms=average(total_run_ms, int(finished)),
        max_run_ms=to_ms(max_seconds),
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
        avg_ms=average(int(total), int(calls)),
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
