"""Public API for the `execution` module (ADR-0003).

Other modules import ONLY from here — never from execution.models, execution.repo,
or execution.executor directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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
from src.execution.schemas import TradeDTO, TradeIntentDTO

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


async def list_recent_trades(
    session: AsyncSession, limit: int = 50
) -> list[TradeDTO]:
    """Read-only accessor for the dashboard — most recent trades, newest first."""
    rows = await repo.list_recent_trades(session, limit)
    return [repo.to_trade_dto(row) for row in rows]


# Asset-mapping surface re-exported here so other modules (risk) reach it via
# `execution.api` only, per ADR-0003 — never `execution.asset_mapping` directly.
__all__ = [
    "AssetCode",
    "CapitalEpic",
    "ExecutionService",
    "ReconcileResult",
    "TradeDTO",
    "TradeIntentDTO",
    "UnsupportedAssetError",
    "create_trade_intent",
    "execution_service_cm",
    "list_recent_trades",
    "reconcile_open_trades",
    "resolve_epic",
]
