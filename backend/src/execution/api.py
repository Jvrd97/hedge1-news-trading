"""Public API for the `execution` module (ADR-0003).

Other modules import ONLY from here — never from execution.models, execution.repo,
or execution.executor directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from src.execution import repo
from src.execution.asset_mapping import (
    CapitalEpic,
    UnsupportedAssetError,
    resolve_epic,
)
from src.execution.enums import AssetCode
from src.execution.executor import ExecutionServiceImpl
from src.execution.reconciler import ReconcileResult, reconcile_open_trades
from src.execution.repo import PnlBucket, PnlGrain, RunExecutionStats
from src.execution.schemas import TradeDTO, TradeIntentDTO, TradeMarkerDTO

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.shared.clients.capital_com import CapitalClient


class ExecutionService(Protocol):
    async def execute(self, intent: TradeIntentDTO) -> TradeDTO: ...

    async def has_active_trade_for_asset(self, asset: str) -> bool: ...

    async def list_open_trades(self) -> list[TradeDTO]: ...


@asynccontextmanager
async def execution_service_cm(
    session: AsyncSession,
    capital_client: CapitalClient,
) -> AsyncIterator[ExecutionService]:
    yield ExecutionServiceImpl(session=session, capital_client=capital_client)


async def create_trade_intent(
    session: AsyncSession,
    *,
    signal_id: int,
    asset: str,
    direction: str,
    size: Decimal,
    take_profit_price: Decimal,
    stop_loss_price: Decimal,
    entry_price_estimate: Decimal,
) -> TradeIntentDTO:
    """Persist a risk-approved TradeIntent and commit. Called by `risk`.

    The `trade_intents.signal_id` UNIQUE constraint guarantees one intent per
    signal — a second call for the same signal raises IntegrityError.
    """
    row = await repo.insert_trade_intent(
        session,
        signal_id=signal_id,
        asset=asset,
        direction=direction,
        size=size,
        take_profit_price=take_profit_price,
        stop_loss_price=stop_loss_price,
        entry_price_estimate=entry_price_estimate,
    )
    await session.commit()
    await session.refresh(row)
    return repo.to_intent_dto(row)


async def list_recent_trades(session: AsyncSession, limit: int = 50) -> list[TradeDTO]:
    """Read-only accessor for the dashboard — most recent trades, newest first."""
    rows = await repo.list_recent_trades(session, limit)
    return [repo.to_trade_dto(row) for row in rows]


async def list_trade_markers_for_asset_window(
    session: AsyncSession,
    asset: str,
    from_dt: datetime,
    to_dt: datetime,
) -> list[TradeMarkerDTO]:
    """Chart-marker DTOs for `asset` with entry inside `[from_dt, to_dt]`.

    Joins `trades` with `trade_intents` so the dashboard never reads either
    table directly (ADR-0003). The dashboard composes these with
    `analysis.synthesis_ids_by_signal_ids` to attach the synthesis link.
    """
    rows = await repo.list_trades_for_asset_window(session, asset, from_dt, to_dt)
    return [
        TradeMarkerDTO(
            trade_id=trade.id,
            intent_id=trade.intent_id,
            signal_id=signal_id,
            asset=trade.asset,
            direction=trade.direction,
            entry_ts=trade.created_at,
            entry_price=trade.entry_price_estimate,
            sl_price=trade.stop_loss_price,
            tp_price=trade.take_profit_price,
            exit_ts=trade.closed_at,
            exit_price=trade.closed_price,
        )
        for trade, signal_id in rows
    ]


async def get_trade_for_signal_id(session: AsyncSession, signal_id: int) -> TradeDTO | None:
    """The trade (if any) produced from `signal_id`.

    Used by the chart decision endpoint to attach a trade outcome to a
    synthesis. Returns None when the signal never produced an executed trade.
    """
    row = await repo.get_trade_for_signal_id(session, signal_id)
    return None if row is None else repo.to_trade_dto(row)


async def execution_stats_for_signal_ids(
    session: AsyncSession, signal_ids: list[int]
) -> RunExecutionStats:
    """Execution-side aggregates for one orchestrator run's signals.

    Composed by the dashboard with `analysis.signal_ids_for_run(run_id)` —
    keeps signals (analysis-owned) out of execution's SQL surface (ADR-0003).
    """
    return await repo.execution_stats_for_signal_ids(session, signal_ids)


async def realized_pnl_by_period(session: AsyncSession, grain: PnlGrain) -> list[PnlBucket]:
    """Realized P&L bucketed by 'month' or 'year', oldest first.

    Cross-module accessor for the dashboard P&L card (ADR-0003) — the
    dashboard never reads `trades` directly. Computed server-side via
    `date_trunc`, FAILED trades excluded.
    """
    return await repo.pnl_by_period(session, grain)


# Asset-mapping surface re-exported here so other modules (risk) reach it via
# `execution.api` only, per ADR-0003 — never `execution.asset_mapping` directly.
__all__ = [
    "AssetCode",
    "CapitalEpic",
    "ExecutionService",
    "PnlBucket",
    "PnlGrain",
    "ReconcileResult",
    "RunExecutionStats",
    "TradeDTO",
    "TradeIntentDTO",
    "TradeMarkerDTO",
    "UnsupportedAssetError",
    "create_trade_intent",
    "execution_service_cm",
    "execution_stats_for_signal_ids",
    "get_trade_for_signal_id",
    "list_recent_trades",
    "list_trade_markers_for_asset_window",
    "realized_pnl_by_period",
    "reconcile_open_trades",
    "resolve_epic",
]
