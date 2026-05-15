"""Public API for the `prices` module (ADR-0003).

Exposes a Protocol slice for cross-module use and the FastAPI route serving
candle history to the frontend. Other modules import only from here — never
from prices.models, prices.repo, prices.services, or prices.adapters.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Protocol

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy.ext.asyncio import AsyncSession

from src.prices import repo
from src.prices.schemas import Candle
from src.prices.services import PricesServiceImpl
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_session


class PricesService(Protocol):
    async def backfill(self) -> dict[str, int]: ...

    async def get_history(self, epic: str) -> list[Candle]: ...

    def list_tracked_epics(self) -> list[str]: ...


@asynccontextmanager
async def prices_service_cm(
    session: AsyncSession,
    capital_client: CapitalClient,
) -> AsyncIterator[PricesService]:
    yield PricesServiceImpl(session=session, capital_client=capital_client)


async def get_history(session: AsyncSession, epic: str) -> list[Candle]:
    """Read-only accessor for downstream modules — all candles for one epic,
    oldest first."""
    rows = await repo.list_history(session, epic)
    return [repo.to_candle(row) for row in rows]


def list_tracked_epics() -> list[str]:
    """The hardcoded watch list backed by the backfill."""
    return PricesServiceImpl.list_tracked_epics()


# ── FastAPI route: GET /api/prices/{epic}/history ────────────────────────────


class CandleDTO(BaseModel):
    """JSON shape for one candle. Decimals serialize as strings to avoid float drift."""

    model_config = ConfigDict(from_attributes=True)

    epic: str
    ts: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None

    @field_serializer("open", "high", "low", "close")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)

    @field_serializer("volume")
    def _opt_decimal_to_str(self, value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    @classmethod
    def from_candle(cls, candle: Candle) -> CandleDTO:
        return cls(
            epic=candle.epic,
            ts=candle.ts.isoformat(),
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
        )


class BackfillResult(BaseModel):
    """JSON shape for POST /api/prices/backfill — candles written per epic."""

    written: dict[str, int]


router = APIRouter(tags=["prices"])


@router.get("/prices/{epic}/history", response_model=list[CandleDTO])
async def get_price_history(
    epic: str,
    session: AsyncSession = Depends(get_session),
) -> list[CandleDTO]:
    """Daily OHLC candle history for one epic, oldest first. Empty array if the
    epic has not been backfilled."""
    candles = await get_history(session, epic)
    return [CandleDTO.from_candle(c) for c in candles]


@router.post("/prices/backfill", response_model=BackfillResult)
async def backfill_prices(
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> BackfillResult:
    """Manual backfill — opens a Capital.com session, upserts daily history for
    every tracked epic. Idempotent via `UNIQUE(epic, ts)`.

    Per ADR-0010 the canonical trigger is `hedge1-cli backfill-prices` (cron);
    this endpoint exists so the tickers page can offer a one-click flow.
    """
    try:
        async with (
            CapitalClient.create(settings) as capital,
            prices_service_cm(session, capital) as svc,
        ):
            written = await svc.backfill()
    except IncompatibleAccountConfig as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except CapitalAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com auth failed: {exc}",
        ) from exc
    except CapitalTransportError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com transport error: {exc}",
        ) from exc
    return BackfillResult(written=written)


__all__ = [
    "BackfillResult",
    "Candle",
    "CandleDTO",
    "PricesService",
    "get_history",
    "list_tracked_epics",
    "prices_service_cm",
    "router",
]
