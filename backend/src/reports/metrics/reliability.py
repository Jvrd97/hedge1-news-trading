# [review:need-review] selfreview-04
# summary: reliability — runs per status with the error of each failed one,
# trades per status with the broker's reason, intents that never got sent.
"""What broke in the period, and what it said.

A counter of failures is the number the dashboard already shows. What it
cannot answer is the only question worth asking of it — *why* — so every
failure in this group travels with its own text: `orchestrator_runs.error` for
a run, `trades.failure_reason` for an execution attempt.

Both texts are truncated in SQL, at `MAX_REASON_CHARS`, before anything is
grouped. Grouping full text and truncating the labels afterwards would let two
different reasons print as one line; this way the label and the bucket are the
same string by construction.

Only the database is read here. Timeouts and container restarts live in the
log files and are a later slice — a failure this group cannot see is one it
stays silent about rather than guessing at.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.execution.enums import TradeStatus
from src.execution.models import Trade, TradeIntent
from src.orchestrator.models import OrchestratorRun
from src.orchestrator.repo import COMPLETED, FAILED, RUNNING
from src.reports.metrics.common import count_in_period, share

# Run states the orchestrator writes, in a fixed order so the stored JSON and
# the UI table never reshuffle. The strings come from `orchestrator.repo`
# rather than being spelled again here: one definition, one place to rename.
RUN_STATUSES: tuple[str, ...] = (RUNNING, COMPLETED, FAILED)

# Any run status not in the list above. A state added to the orchestrator
# shows up as unrecognised in the report instead of vanishing from the total.
RUN_STATUS_OTHER = "other"

# Trade states, in FSM order. PENDING and SENT are non-terminal: an attempt in
# one of them neither succeeded nor failed, it never resolved.
TRADE_STATUSES: tuple[str, ...] = tuple(status.value for status in TradeStatus)

_UNRESOLVED_STATUSES = frozenset({TradeStatus.PENDING.value, TradeStatus.SENT.value})

# Bucket for a failed trade whose `failure_reason` is NULL. Naming it is the
# point: "one failure, cause not recorded" is a finding about the executor,
# and it must not read as one failure with a cause nobody bothered to show.
UNRECORDED_FAILURE = "unrecorded"

# How much of an error text travels into the report. Long enough to identify
# the failure, short enough that a stack trace cannot fill a JSONB column.
MAX_REASON_CHARS = 200

MAX_FAILED_RUNS = 20
MAX_TRADE_FAILURES = 50
MAX_FAILURE_REASONS = 20


@dataclass(frozen=True, slots=True)
class RunFailure:
    """One orchestrator tick that ended in `failed`, with what it reported."""

    run_id: int
    started_at: datetime
    finished_at: datetime | None
    error: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "started_at": self.started_at.isoformat(),
            "finished_at": None if self.finished_at is None else self.finished_at.isoformat(),
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class TradeFailure:
    """One execution attempt the broker refused, with the reason it gave."""

    trade_id: int
    intent_id: int
    asset: str
    created_at: datetime
    reason: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "trade_id": self.trade_id,
            "intent_id": self.intent_id,
            "asset": self.asset,
            "created_at": self.created_at.isoformat(),
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class Reliability:
    """What the period tried to do and what refused to happen.

    `intents_without_trade` is the quietest failure of the three: an approved
    intent that never became a `trades` row at all. Nothing was rejected, so
    nothing carries a reason — the intent simply stops, and only counting it
    against the intents makes it visible.

    Both rates are `None` rather than zero when there was nothing to divide
    by. A period with no runs did not have a 0% failure rate.
    """

    runs: int
    by_status: tuple[tuple[str, int], ...]
    failed_runs: tuple[RunFailure, ...]
    run_failure_rate_pct: float | None
    intents: int
    intents_without_trade: int
    trades: int
    by_trade_status: tuple[tuple[str, int], ...]
    confirmed_trades: int
    failed_trades: int
    unresolved_trades: int
    failure_rate_pct: float | None
    by_failure: tuple[tuple[str, int], ...]
    failures: tuple[TradeFailure, ...]
    truncated: bool

    def status_count(self, status: str) -> int:
        """Runs in one state. Raises `KeyError` on an unknown state."""
        return _lookup(self.by_status, status)

    def trade_status_count(self, status: str) -> int:
        """Trades in one FSM state. Raises `KeyError` on an unknown state."""
        return _lookup(self.by_trade_status, status)

    def as_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            "by_status": [{"status": name, "count": count} for name, count in self.by_status],
            "failed_runs": [failure.as_dict() for failure in self.failed_runs],
            "run_failure_rate_pct": self.run_failure_rate_pct,
            "intents": self.intents,
            "intents_without_trade": self.intents_without_trade,
            "trades": self.trades,
            "by_trade_status": [
                {"status": name, "count": count} for name, count in self.by_trade_status
            ],
            "confirmed_trades": self.confirmed_trades,
            "failed_trades": self.failed_trades,
            "unresolved_trades": self.unresolved_trades,
            "failure_rate_pct": self.failure_rate_pct,
            "by_failure": [
                {"reason": reason, "count": count} for reason, count in self.by_failure
            ],
            "failures": [failure.as_dict() for failure in self.failures],
            "truncated": self.truncated,
        }


def _lookup(pairs: tuple[tuple[str, int], ...], key: str) -> int:
    for name, count in pairs:
        if name == key:
            return count
    raise KeyError(key)


async def collect_reliability(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Reliability:
    """Failures of the period, each with whatever the system recorded about it.

    Runs are cut on `started_at` and everything downstream on `created_at`,
    which is what the rest of the report does. A run that started inside the
    window and failed after it still belongs to the window it started in: the
    work it wasted was this period's work.
    """
    by_status = await _runs_by_status(session, period_start, period_end)
    runs = sum(count for _, count in by_status)
    failed_runs = await _failed_runs(session, period_start, period_end)

    by_trade_status = await _trades_by_status(session, period_start, period_end)
    trades = sum(count for _, count in by_trade_status)
    unresolved = sum(
        count for status, count in by_trade_status if status in _UNRESOLVED_STATUSES
    )
    failed_trades = _lookup(by_trade_status, TradeStatus.FAILED.value)
    by_failure = await _failures_by_reason(session, period_start, period_end)
    failures = await _trade_failures(session, period_start, period_end)

    intents = int(
        (
            await session.execute(
                count_in_period(TradeIntent, TradeIntent.created_at, period_start, period_end)
            )
        ).scalar_one()
    )
    return Reliability(
        runs=runs,
        by_status=by_status,
        failed_runs=failed_runs[:MAX_FAILED_RUNS],
        run_failure_rate_pct=share(_lookup(by_status, FAILED), runs or None),
        intents=intents,
        intents_without_trade=await _intents_without_trade(
            session, period_start, period_end
        ),
        trades=trades,
        by_trade_status=by_trade_status,
        confirmed_trades=_lookup(by_trade_status, TradeStatus.CONFIRMED.value),
        failed_trades=failed_trades,
        unresolved_trades=unresolved,
        failure_rate_pct=share(failed_trades, trades or None),
        by_failure=by_failure[:MAX_FAILURE_REASONS],
        failures=failures[:MAX_TRADE_FAILURES],
        truncated=(
            len(failed_runs) > MAX_FAILED_RUNS
            or len(failures) > MAX_TRADE_FAILURES
            or len(by_failure) > MAX_FAILURE_REASONS
        ),
    )


async def _runs_by_status(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[tuple[str, int], ...]:
    rows = await session.execute(
        select(OrchestratorRun.status, func.count())
        .where(
            OrchestratorRun.started_at >= period_start,
            OrchestratorRun.started_at < period_end,
        )
        .group_by(OrchestratorRun.status)
    )
    tallied: dict[str, int] = dict.fromkeys(RUN_STATUSES, 0)
    tallied[RUN_STATUS_OTHER] = 0
    for status, count in rows:
        key = str(status) if str(status) in tallied else RUN_STATUS_OTHER
        tallied[key] += int(count)
    return tuple((status, tallied[status]) for status in (*RUN_STATUSES, RUN_STATUS_OTHER))


async def _failed_runs(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[RunFailure, ...]:
    rows = await session.execute(
        select(
            OrchestratorRun.id,
            OrchestratorRun.started_at,
            OrchestratorRun.finished_at,
            func.left(OrchestratorRun.error, MAX_REASON_CHARS),
        )
        .where(
            OrchestratorRun.started_at >= period_start,
            OrchestratorRun.started_at < period_end,
            OrchestratorRun.status == FAILED,
        )
        .order_by(OrchestratorRun.started_at.desc(), OrchestratorRun.id.desc())
        .limit(MAX_FAILED_RUNS + 1)
    )
    return tuple(
        RunFailure(
            run_id=int(run_id),
            started_at=started_at,
            finished_at=finished_at,
            error=None if error is None else str(error),
        )
        for run_id, started_at, finished_at, error in rows
    )


async def _trades_by_status(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[tuple[str, int], ...]:
    rows = await session.execute(
        select(Trade.status, func.count())
        .where(Trade.created_at >= period_start, Trade.created_at < period_end)
        .group_by(Trade.status)
    )
    tallied: dict[str, int] = dict.fromkeys(TRADE_STATUSES, 0)
    for status, count in rows:
        # The FSM is closed: an unknown state means the enum drifted from the
        # column, which is a bug to see rather than a bucket to hide it in.
        tallied[str(status)] = tallied.get(str(status), 0) + int(count)
    return tuple((status, tallied[status]) for status in TRADE_STATUSES)


async def _failures_by_reason(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[tuple[str, int], ...]:
    reason = func.coalesce(
        func.left(Trade.failure_reason, MAX_REASON_CHARS), UNRECORDED_FAILURE
    )
    rows = await session.execute(
        select(reason, func.count())
        .where(
            Trade.created_at >= period_start,
            Trade.created_at < period_end,
            Trade.status == TradeStatus.FAILED,
        )
        .group_by(reason)
    )
    tallied = [(str(text), int(count)) for text, count in rows]
    # Loudest first, ties broken by text so two collections agree.
    tallied.sort(key=lambda item: (-item[1], item[0]))
    return tuple(tallied)


async def _trade_failures(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> tuple[TradeFailure, ...]:
    rows = await session.execute(
        select(
            Trade.id,
            Trade.intent_id,
            Trade.asset,
            Trade.created_at,
            func.left(Trade.failure_reason, MAX_REASON_CHARS),
        )
        .where(
            Trade.created_at >= period_start,
            Trade.created_at < period_end,
            Trade.status == TradeStatus.FAILED,
        )
        .order_by(Trade.created_at.desc(), Trade.id.desc())
        .limit(MAX_TRADE_FAILURES + 1)
    )
    return tuple(
        TradeFailure(
            trade_id=int(trade_id),
            intent_id=int(intent_id),
            asset=str(asset),
            created_at=created_at,
            reason=None if reason is None else str(reason),
        )
        for trade_id, intent_id, asset, created_at, reason in rows
    )


async def _intents_without_trade(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> int:
    """Approved intents the executor never turned into an attempt at all."""
    attempted = select(Trade.id).where(Trade.intent_id == TradeIntent.id).exists()
    result = await session.execute(
        select(func.count())
        .select_from(TradeIntent)
        .where(
            TradeIntent.created_at >= period_start,
            TradeIntent.created_at < period_end,
            ~attempted,
        )
    )
    return int(result.scalar_one())
