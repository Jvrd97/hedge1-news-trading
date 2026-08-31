# [review:need-review] apikeys-01
# summary: the backfill and quotes routes take resolved Settings, so they log
# in with the broker key stored in the settings row when there is one.
"""Public API for the `prices` module (ADR-0003).

Exposes a Protocol slice for cross-module use and the FastAPI route serving
candle history to the frontend. Other modules import only from here — never
from prices.models, prices.repo, prices.services, or prices.adapters.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy.ext.asyncio import AsyncSession

from src.prices import repo
from src.prices.indicators import (
    is_degenerate_window,
    rsi,
    rsi_or_none,
    sma,
    sma_or_none,
)
from src.prices.schemas import Candle
from src.prices.services import PricesServiceImpl
from src.settings.credentials import get_resolved_settings
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.clients.capital_com.repo import get_tradeable_epics
from src.shared.config import Settings
from src.shared.db.session import get_session


class PricesService(Protocol):
    async def backfill(
        self, *, resolution: str = "DAY", max_bars: int | None = None
    ) -> dict[str, int]: ...

    async def get_history(
        self, epic: str, *, resolution: str = "DAY", limit: int | None = None
    ) -> list[Candle]: ...

    async def list_tracked_epics(self) -> list[str]: ...


@asynccontextmanager
async def prices_service_cm(
    session: AsyncSession,
    capital_client: CapitalClient,
) -> AsyncIterator[PricesService]:
    yield PricesServiceImpl(session=session, capital_client=capital_client)


async def get_history(
    session: AsyncSession,
    epic: str,
    *,
    resolution: str = "DAY",
    limit: int | None = None,
) -> list[Candle]:
    """Read-only accessor for downstream modules — candles for one epic at one
    resolution, oldest first. ``limit`` keeps only the most recent N rows."""
    rows = await repo.list_history(session, epic, resolution=resolution, limit=limit)
    return [repo.to_candle(row) for row in rows]


async def list_tracked_epics(session: AsyncSession) -> list[str]:
    """Tradeable-epic strings from `capital_com_epics`. Backs the watch list
    used by backfill and the tickers UI."""
    rows = await get_tradeable_epics(session)
    return [row.epic for row in rows]


# ── FastAPI route: GET /api/prices/{epic}/history ────────────────────────────


class CandleDTO(BaseModel):
    """JSON shape for one candle. Decimals serialize as strings to avoid float drift."""

    model_config = ConfigDict(from_attributes=True)

    epic: str
    ts: str
    resolution: str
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
            resolution=candle.resolution,
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
        )


class BackfillResult(BaseModel):
    """JSON shape for POST /api/prices/backfill — candles written per epic."""

    written: dict[str, int]


class QuoteDTO(BaseModel):
    """JSON shape for one live quote. Decimals serialize as strings."""

    bid: Decimal
    ask: Decimal
    mid: Decimal
    fetched_at: datetime

    @field_serializer("bid", "ask", "mid")
    def _decimal_to_str(self, value: Decimal) -> str:
        return str(value)


class QuotesResponse(BaseModel):
    """JSON shape for GET /api/quotes — epic → quote (or error string)."""

    quotes: dict[str, QuoteDTO]
    errors: dict[str, str]


router = APIRouter(tags=["prices"])


@router.get("/prices/{epic}/history", response_model=list[CandleDTO])
async def get_price_history(
    epic: str,
    resolution: str = Query(default="DAY"),
    limit: int | None = Query(default=None, ge=1),
    session: AsyncSession = Depends(get_session),
) -> list[CandleDTO]:
    """OHLC candle history for one epic at one resolution, oldest first. Empty
    array if the epic has not been backfilled. ``limit`` keeps only the most
    recent N rows."""
    candles = await get_history(session, epic, resolution=resolution, limit=limit)
    return [CandleDTO.from_candle(c) for c in candles]


@router.post("/prices/backfill", response_model=BackfillResult)
async def backfill_prices(
    resolution: str = Query(default="DAY"),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_resolved_settings),
) -> BackfillResult:
    """Manual backfill — opens a Capital.com session, upserts history at the
    given resolution for every tracked epic. Idempotent via
    `UNIQUE(epic, ts, resolution)`.

    Per ADR-0010 the canonical trigger is `hedge1-cli backfill-prices` (cron);
    this endpoint exists so the tickers page can offer a one-click flow.
    """
    try:
        async with (
            CapitalClient.create(settings) as capital,
            prices_service_cm(session, capital) as svc,
        ):
            written = await svc.backfill(resolution=resolution)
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


@router.get("/quotes", response_model=QuotesResponse)
async def get_quotes(
    epic: list[str] = Query(default_factory=list),
    settings: Settings = Depends(get_resolved_settings),
) -> QuotesResponse:
    """Live bid/ask snapshot for one or more epics — used by the trades page to
    compute current P&L. Errors are returned per-epic rather than failing the
    whole batch."""
    if not epic:
        return QuotesResponse(quotes={}, errors={})

    quotes: dict[str, QuoteDTO] = {}
    errors: dict[str, str] = {}
    unique_epics = list(dict.fromkeys(epic))
    try:
        async with CapitalClient.create(settings) as capital:
            for e in unique_epics:
                try:
                    q = await capital.get_quote(e)
                except (CapitalAuthError, CapitalTransportError) as exc:
                    errors[e] = str(exc)
                    continue
                quotes[e] = QuoteDTO(
                    bid=q.bid, ask=q.ask, mid=q.mid(), fetched_at=q.fetched_at
                )
    except IncompatibleAccountConfig as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except CapitalAuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Capital.com auth failed: {exc}",
        ) from exc
    return QuotesResponse(quotes=quotes, errors=errors)


__all__ = [
    "BackfillResult",
    "Candle",
    "CandleDTO",
    "PricesService",
    "QuoteDTO",
    "QuotesResponse",
    "get_history",
    "is_degenerate_window",
    "list_tracked_epics",
    "prices_service_cm",
    "router",
    "rsi",
    "rsi_or_none",
    "sma",
    "sma_or_none",
]
