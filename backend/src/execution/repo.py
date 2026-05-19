"""Data access for the execution module — `trade_intents` and `trades`.

Functions take `session` first and never commit — the caller owns transaction
boundaries (ADR-0011: each external call gets its own short transaction).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.execution.enums import TradeStatus
from src.execution.models import Trade, TradeIntent
from src.execution.schemas import TradeDTO, TradeIntentDTO

PnlGrain = Literal["month", "year"]


@dataclass(frozen=True)
class RunExecutionStats:
    """Execution-side aggregates for a list of signal_ids (one orchestrator run).

    `filled` is the count of signals that produced a non-FAILED trade row;
    `closed` is the subset of those that have a `closed_at` timestamp.
    `wins` / `losses` count by realized P&L sign on closed trades. `realized`
    is the Decimal sum of realized P&L across closed trades (FAILED excluded).
    """

    intents_count: int
    filled: int
    closed: int
    wins: int
    losses: int
    realized: Decimal


@dataclass(frozen=True)
class PnlBucket:
    """One time-bucket of realized P&L aggregated across closed trades.

    `bucket_start` is the truncated period start (UTC). `realized` sums
    `(closed_price - entry_price_estimate) * size * direction_sign` across
    every trade that closed within the bucket. FAILED trades are excluded,
    matching the dashboard `bucketizeTrades` rule.
    """

    bucket_start: datetime
    realized: Decimal
    wins: int
    losses: int
    closed: int


# A trade is "active" while it occupies the partial-unique slot for its asset.
_ACTIVE_STATUSES: tuple[str, ...] = (
    TradeStatus.PENDING.value,
    TradeStatus.SENT.value,
    TradeStatus.CONFIRMED.value,
)


def to_intent_dto(row: TradeIntent) -> TradeIntentDTO:
    return TradeIntentDTO(
        id=row.id,
        signal_id=row.signal_id,
        asset=row.asset,
        direction=row.direction,
        size=row.size,
        take_profit_price=row.take_profit_price,
        stop_loss_price=row.stop_loss_price,
        entry_price_estimate=row.entry_price_estimate,
        created_at=row.created_at,
    )


def to_trade_dto(row: Trade) -> TradeDTO:
    return TradeDTO(
        id=row.id,
        intent_id=row.intent_id,
        asset=row.asset,
        direction=row.direction,
        size=row.size,
        entry_price_estimate=row.entry_price_estimate,
        take_profit_price=row.take_profit_price,
        stop_loss_price=row.stop_loss_price,
        status=TradeStatus(row.status),
        broker_deal_reference=row.broker_deal_reference,
        broker_order_id=row.broker_order_id,
        failure_reason=row.failure_reason,
        closed_at=row.closed_at,
        closed_price=row.closed_price,
        created_at=row.created_at,
    )


async def insert_trade_intent(
    session: AsyncSession,
    *,
    signal_id: int,
    asset: str,
    direction: str,
    size: Decimal,
    take_profit_price: Decimal,
    stop_loss_price: Decimal,
    entry_price_estimate: Decimal,
) -> TradeIntent:
    intent = TradeIntent(
        signal_id=signal_id,
        asset=asset,
        direction=direction,
        size=size,
        take_profit_price=take_profit_price,
        stop_loss_price=stop_loss_price,
        entry_price_estimate=entry_price_estimate,
    )
    session.add(intent)
    await session.flush()
    return intent


async def insert_trade(
    session: AsyncSession,
    *,
    intent: TradeIntentDTO,
    status: TradeStatus,
) -> Trade:
    """INSERT a trade row in `status` (normally PENDING). The partial-unique index
    `trades_active_per_asset` raises IntegrityError if the asset already has an
    active trade."""
    trade = Trade(
        intent_id=intent.id,
        asset=intent.asset,
        direction=intent.direction,
        size=intent.size,
        entry_price_estimate=intent.entry_price_estimate,
        take_profit_price=intent.take_profit_price,
        stop_loss_price=intent.stop_loss_price,
        status=status.value,
    )
    session.add(trade)
    await session.flush()
    return trade


async def get_trade_by_intent(session: AsyncSession, intent_id: int) -> Trade | None:
    stmt = select(Trade).where(Trade.intent_id == intent_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_intent(session: AsyncSession, intent_id: int) -> TradeIntent | None:
    return await session.get(TradeIntent, intent_id)


async def has_active_trade(session: AsyncSession, asset: str) -> bool:
    """True if `asset` has a non-terminal, not-closed trade."""
    stmt = (
        select(Trade.id)
        .where(
            Trade.asset == asset,
            Trade.status.in_(_ACTIVE_STATUSES),
            Trade.closed_at.is_(None),
        )
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar() is not None


async def list_open_trades(session: AsyncSession) -> list[Trade]:
    """All non-terminal, not-closed trades (PENDING/SENT/CONFIRMED)."""
    stmt = (
        select(Trade)
        .where(Trade.status.in_(_ACTIVE_STATUSES), Trade.closed_at.is_(None))
        .order_by(Trade.created_at.desc())
    )
    result = await session.execute(stmt)
    return list(result.scalars())


async def list_recent_trades(session: AsyncSession, limit: int = 50) -> list[Trade]:
    """Most recent trades regardless of status, newest first."""
    stmt = select(Trade).order_by(Trade.created_at.desc()).limit(limit)
    result = await session.execute(stmt)
    return list(result.scalars())


async def list_trades_for_asset_window(
    session: AsyncSession,
    asset: str,
    from_dt: datetime,
    to_dt: datetime,
) -> list[tuple[Trade, int]]:
    """Trades for `asset` whose `created_at` falls in `[from_dt, to_dt]`.

    Each row is paired with the originating `signal_id` (joined via
    `trade_intents`). Used by the chart-markers endpoint to overlay executed
    trades on a price chart. Ordered by entry timestamp ascending.
    """
    stmt = (
        select(Trade, TradeIntent.signal_id)
        .join(TradeIntent, Trade.intent_id == TradeIntent.id)
        .where(
            Trade.asset == asset,
            Trade.created_at >= from_dt,
            Trade.created_at <= to_dt,
        )
        .order_by(Trade.created_at.asc())
    )
    result = await session.execute(stmt)
    return [(row.Trade, int(row.signal_id)) for row in result.all()]


async def get_trade_for_signal_id(session: AsyncSession, signal_id: int) -> Trade | None:
    """The single trade (if any) produced by `signal_id`.

    UNIQUE(trade_intents.signal_id) + UNIQUE(trades.intent_id) guarantees at
    most one trade per signal. Returns None when the signal never produced an
    intent or the intent was never executed.
    """
    stmt = (
        select(Trade)
        .join(TradeIntent, Trade.intent_id == TradeIntent.id)
        .where(TradeIntent.signal_id == signal_id)
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_trades_pending_close_check(session: AsyncSession) -> list[Trade]:
    """CONFIRMED trades that have a broker deal id and aren't yet marked closed.

    These are the candidates the reconciler diffs against the broker's open
    positions list — any whose deal id is no longer open server-side has been
    closed (stop-loss / take-profit / manual) and needs its close recorded.
    """
    stmt = (
        select(Trade)
        .where(
            Trade.status == TradeStatus.CONFIRMED.value,
            Trade.closed_at.is_(None),
            Trade.broker_order_id.is_not(None),
        )
        .order_by(Trade.created_at.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars())


async def mark_trade_closed(
    session: AsyncSession,
    *,
    trade_id: int,
    closed_at: datetime,
    closed_price: Decimal,
) -> Trade | None:
    """UPDATE one trade with its broker-side close. Returns the refreshed row.

    Idempotent: only matches rows where `closed_at IS NULL`, so a concurrent
    reconciler run that already closed the row results in a no-op (None return).
    """
    trade = await session.get(Trade, trade_id)
    if trade is None or trade.closed_at is not None:
        return trade
    trade.closed_at = closed_at
    trade.closed_price = closed_price
    await session.flush()
    return trade


async def execution_stats_for_signal_ids(
    session: AsyncSession,
    signal_ids: list[int],
) -> RunExecutionStats:
    """Aggregate trade outcomes for a list of signal_ids.

    The dashboard run-detail view composes this with
    `analysis.signal_ids_for_run(run_id)` so each module keeps ownership of
    its own tables (ADR-0003). Returns zeros when `signal_ids` is empty.
    """
    if not signal_ids:
        return RunExecutionStats(
            intents_count=0,
            filled=0,
            closed=0,
            wins=0,
            losses=0,
            realized=Decimal("0"),
        )
    direction_sign = case(
        (Trade.direction == "BUY", Decimal("1")),
        else_=Decimal("-1"),
    )
    pnl_expr = (Trade.closed_price - Trade.entry_price_estimate) * Trade.size * direction_sign
    is_closed = (Trade.closed_at.is_not(None)) & (Trade.closed_price.is_not(None))
    is_filled = Trade.status != TradeStatus.FAILED.value

    intents_count = (
        await session.execute(
            select(func.count(TradeIntent.id)).where(TradeIntent.signal_id.in_(signal_ids))
        )
    ).scalar_one()

    agg = (
        await session.execute(
            select(
                func.count(Trade.id).filter(is_filled),
                func.count(Trade.id).filter(is_filled & is_closed),
                func.sum(case((is_filled & is_closed & (pnl_expr >= 0), 1), else_=0)),
                func.sum(case((is_filled & is_closed & (pnl_expr < 0), 1), else_=0)),
                func.coalesce(
                    func.sum(case((is_filled & is_closed, pnl_expr), else_=Decimal("0"))),
                    Decimal("0"),
                ),
            )
            .select_from(Trade)
            .join(TradeIntent, Trade.intent_id == TradeIntent.id)
            .where(TradeIntent.signal_id.in_(signal_ids))
        )
    ).one()
    filled, closed, wins, losses, realized = agg
    return RunExecutionStats(
        intents_count=int(intents_count or 0),
        filled=int(filled or 0),
        closed=int(closed or 0),
        wins=int(wins or 0),
        losses=int(losses or 0),
        realized=Decimal(str(realized)),
    )


async def pnl_by_period(
    session: AsyncSession,
    grain: PnlGrain,
) -> list[PnlBucket]:
    """Realized P&L bucketed by month or year, oldest first.

    Uses Postgres `date_trunc` so a trade closed on 2026-03-15 lands in the
    2026-03-01 bucket (month grain) or 2026-01-01 (year grain). FAILED trades
    are excluded — they have a `closed_at` from the broker rejection stamp but
    no real P&L. Direction sign mirrors the dashboard's `bucketizeTrades`
    (BUY = +1, SELL = -1).
    """
    direction_sign = case(
        (Trade.direction == "BUY", Decimal("1")),
        else_=Decimal("-1"),
    )
    pnl_expr = (Trade.closed_price - Trade.entry_price_estimate) * Trade.size * direction_sign
    bucket = func.date_trunc(grain, Trade.closed_at).label("bucket_start")
    stmt = (
        select(
            bucket,
            func.coalesce(func.sum(pnl_expr), Decimal("0")).label("realized"),
            func.sum(case((pnl_expr >= 0, 1), else_=0)).label("wins"),
            func.sum(case((pnl_expr < 0, 1), else_=0)).label("losses"),
            func.count().label("closed"),
        )
        .where(
            Trade.status != TradeStatus.FAILED.value,
            Trade.closed_at.is_not(None),
            Trade.closed_price.is_not(None),
        )
        .group_by(bucket)
        .order_by(bucket.asc())
    )
    result = await session.execute(stmt)
    return [
        PnlBucket(
            bucket_start=row.bucket_start,
            realized=Decimal(str(row.realized)),
            wins=int(row.wins or 0),
            losses=int(row.losses or 0),
            closed=int(row.closed),
        )
        for row in result.all()
    ]
