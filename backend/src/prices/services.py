"""PricesServiceImpl — backfill OHLC candles from Capital.com at one or more
resolutions, read history.

Per ADR-0011 the backfill is one INSERT...ON CONFLICT per epic, each in its own
transaction. Idempotency comes from the
`UNIQUE(epic, ts, resolution)` constraint, not application locks.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from src.prices import adapters, repo
from src.prices.schemas import Candle
from src.shared.clients.capital_com.repo import get_tradeable_epics

if TYPE_CHECKING:
    from src.shared.clients.capital_com import CapitalClient

logger = logging.getLogger(__name__)

# DAY: ~2 years of trading-day bars in a single request (Capital.com only
# yields trading days). HOUR: ~1 month of 24-bar days, comfortably covers the
# trailing window the synthesizer prompt asks for.
_DEFAULT_MAX_BARS: dict[str, int] = {"DAY": 600, "HOUR": 720, "MINUTE": 1000}
_FALLBACK_MAX_BARS = 600


def _max_bars_for(resolution: str) -> int:
    return _DEFAULT_MAX_BARS.get(resolution, _FALLBACK_MAX_BARS)


class PricesServiceImpl:
    def __init__(
        self,
        *,
        session: AsyncSession,
        capital_client: CapitalClient,
    ) -> None:
        self._session = session
        self._capital = capital_client

    async def backfill(
        self,
        *,
        resolution: str = "DAY",
        max_bars: int | None = None,
    ) -> dict[str, int]:
        """Fetch + upsert history for every tradeable epic at the given
        resolution.

        The watch list is driven by `capital_com_epics.tradeable=true`. One
        Capital.com call and one committed transaction per epic. Returns
        ``{epic: rows_written}``.
        """
        rows = await get_tradeable_epics(self._session)
        epics = [row.epic for row in rows]
        if not epics:
            logger.info("prices_backfill_noop -- no tradeable epics configured")
            return {}
        bars = max_bars if max_bars is not None else _max_bars_for(resolution)
        written: dict[str, int] = {}
        for epic in epics:
            candles = await adapters.fetch_history(
                self._capital, epic, resolution=resolution, max_bars=bars
            )
            count = await repo.upsert_candles(self._session, candles)
            await self._session.commit()
            written[epic] = count
            logger.info(
                "prices_backfill_epic epic=%s resolution=%s candles=%s",
                epic,
                resolution,
                count,
            )
        return written

    async def get_history(
        self,
        epic: str,
        *,
        resolution: str = "DAY",
        limit: int | None = None,
    ) -> list[Candle]:
        """Stored candles for one epic at one resolution, oldest first."""
        rows = await repo.list_history(
            self._session, epic, resolution=resolution, limit=limit
        )
        return [repo.to_candle(row) for row in rows]

    async def list_tracked_epics(self) -> list[str]:
        """Tradeable-epic strings from `capital_com_epics`. Used by the UI to
        decide which tickers to render on the prices page."""
        rows = await get_tradeable_epics(self._session)
        return [row.epic for row in rows]
