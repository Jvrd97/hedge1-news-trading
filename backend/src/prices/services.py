"""PricesServiceImpl — backfill daily candles from Capital.com, read history.

Per ADR-0011 the backfill is one INSERT...ON CONFLICT per epic, each in its own
transaction. The backfill is a one-off CLI command; idempotency comes from the
`UNIQUE(epic, ts)` constraint, not application locks.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncSession

from src.prices import adapters, repo
from src.prices.schemas import Candle

if TYPE_CHECKING:
    from src.shared.clients.capital_com import CapitalClient

logger = logging.getLogger(__name__)

# Hardcoded watch list for slice #1 — a DB-backed registry is a later ticket.
_TRACKED_EPICS: tuple[str, ...] = ("US500", "GOLD", "OIL_CRUDE")

# ~2 years of daily bars in a single request — Capital.com daily resolution
# only yields trading days (~252/yr), so 600 comfortably covers the window.
_BACKFILL_MAX_BARS = 600


class PricesServiceImpl:
    def __init__(
        self,
        *,
        session: AsyncSession,
        capital_client: CapitalClient,
    ) -> None:
        self._session = session
        self._capital = capital_client

    async def backfill(self) -> dict[str, int]:
        """Fetch + upsert daily history for every tracked epic. One Capital.com
        call and one committed transaction per epic. Returns {epic: rows_written}."""
        written: dict[str, int] = {}
        for epic in _TRACKED_EPICS:
            candles = await adapters.fetch_history(
                self._capital, epic, max_bars=_BACKFILL_MAX_BARS
            )
            count = await repo.upsert_candles(self._session, candles)
            await self._session.commit()
            written[epic] = count
            logger.info("prices_backfill_epic epic=%s candles=%s", epic, count)
        return written

    async def get_history(self, epic: str) -> list[Candle]:
        """All stored candles for one epic, oldest first."""
        rows = await repo.list_history(self._session, epic)
        return [repo.to_candle(row) for row in rows]

    @staticmethod
    def list_tracked_epics() -> list[str]:
        return list(_TRACKED_EPICS)
