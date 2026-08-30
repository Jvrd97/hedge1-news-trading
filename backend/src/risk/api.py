"""Public API for the `risk` module (ADR-0003).

Other modules import ONLY from here — never from risk.services directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from src.risk.services import _DEFAULT_MAX_SPREAD_PCT, RiskServiceImpl

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from src.analysis.api import SignalDTO
    from src.execution.api import ExecutionService, TradeIntentDTO
    from src.portfolio.api import PortfolioService
    from src.shared.clients.capital_com import CapitalClient


class RiskService(Protocol):
    async def evaluate_and_persist(
        self, signal: SignalDTO
    ) -> TradeIntentDTO | None: ...


@asynccontextmanager
async def risk_service_cm(
    session: AsyncSession,
    *,
    portfolio: PortfolioService,
    execution: ExecutionService,
    capital_client: CapitalClient,
    max_position_pct: Decimal,
    max_spread_pct: Decimal = _DEFAULT_MAX_SPREAD_PCT,
) -> AsyncIterator[RiskService]:
    yield RiskServiceImpl(
        session=session,
        portfolio=portfolio,
        execution=execution,
        capital_client=capital_client,
        max_position_pct=max_position_pct,
        max_spread_pct=max_spread_pct,
    )


__all__ = ["RiskService", "risk_service_cm"]
