# [review:need-review] selfreview-04
# summary: what the period cost — one ledger, split by stage, by model and by
# run, plus the price of a run, a signal and an executed trade.
"""What the period spent, and what it bought.

`llm_calls` is the ledger — the filter, the classifier and every consilium
turn write a row there. `news_classifications.cost_usd` and
`asset_synthesis.cost_usd` hold copies of the same spend, and adding them in is
how a run gets billed twice, so this group reads the ledger and nothing else.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import LLMCall
from src.reports.metrics.common import (
    ZERO_MONEY,
    money,
    money_text,
    optional_money_text,
    per_unit,
)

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


@dataclass(frozen=True, slots=True)
class CostBucket:
    """Spend under one key — a stage, or a model."""

    key: str
    calls: int
    cost_usd: Decimal

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "calls": self.calls, "cost_usd": money_text(self.cost_usd)}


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
            "cost_usd": money_text(self.cost_usd),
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
            "total_usd": money_text(self.total_usd),
            "calls": self.calls,
            "by_stage": [bucket.as_dict() for bucket in self.by_stage],
            "by_model": [bucket.as_dict() for bucket in self.by_model],
            "by_run": [run.as_dict() for run in self.by_run],
            "unattributed_usd": money_text(self.unattributed_usd),
            "per_run_usd": optional_money_text(self.per_run_usd),
            "per_signal_usd": optional_money_text(self.per_signal_usd),
            "per_trade_usd": optional_money_text(self.per_trade_usd),
            "truncated": self.truncated,
        }


async def collect_cost(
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
            func.coalesce(func.sum(LLMCall.cost_usd), ZERO_MONEY),
            func.count(),
        )
        .where(LLMCall.created_at >= period_start, LLMCall.created_at < period_end)
        .group_by(LLMCall.decision, LLMCall.model, LLMCall.run_id)
    )

    by_stage: dict[str, tuple[int, Decimal]] = {
        stage: (0, ZERO_MONEY) for stage in COST_STAGES
    }
    by_model: dict[str, tuple[int, Decimal]] = {}
    by_run: dict[int, tuple[int, Decimal]] = {}
    total = ZERO_MONEY
    calls = 0
    unattributed = ZERO_MONEY
    for decision, model, run_id, spend, count in rows:
        cost = Decimal(spend)
        calls += int(count)
        total += cost
        stage = _COST_STAGE_BY_DECISION.get(str(decision), COST_STAGE_OTHER)
        by_stage[stage] = _add(by_stage[stage], int(count), cost)
        by_model[str(model)] = _add(
            by_model.get(str(model), (0, ZERO_MONEY)), int(count), cost
        )
        if run_id is None:
            unattributed += cost
            continue
        by_run[int(run_id)] = _add(by_run.get(int(run_id), (0, ZERO_MONEY)), int(count), cost)

    models = sorted(by_model.items(), key=lambda item: (-item[1][1], item[0]))
    runs = sorted(by_run.items(), key=lambda item: (-item[1][1], item[0]))
    return Cost(
        total_usd=money(total),
        calls=calls,
        by_stage=tuple(
            CostBucket(key=stage, calls=by_stage[stage][0], cost_usd=money(by_stage[stage][1]))
            for stage in COST_STAGES
        ),
        by_model=tuple(
            CostBucket(key=model, calls=count, cost_usd=money(cost))
            for model, (count, cost) in models[:MAX_COST_MODELS]
        ),
        by_run=tuple(
            RunCost(run_id=run_id, calls=count, cost_usd=money(cost))
            for run_id, (count, cost) in runs[:MAX_COST_RUNS]
        ),
        unattributed_usd=money(unattributed),
        per_run_usd=per_unit(total, len(by_run)),
        per_signal_usd=per_unit(total, signals),
        per_trade_usd=per_unit(total, executed),
        truncated=len(models) > MAX_COST_MODELS or len(runs) > MAX_COST_RUNS,
    )


def _add(bucket: tuple[int, Decimal], calls: int, cost: Decimal) -> tuple[int, Decimal]:
    return bucket[0] + calls, bucket[1] + cost
