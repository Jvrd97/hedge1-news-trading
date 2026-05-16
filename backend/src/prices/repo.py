"""Data access for the prices module. Functions never commit — the caller owns
the transaction (ADR-0011)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.prices.models import Price
from src.prices.schemas import Candle


def _candle_to_row(candle: Candle) -> dict[str, object]:
    return {
        "epic": candle.epic,
        "ts": candle.ts,
        "resolution": candle.resolution,
        "open": candle.open,
        "high": candle.high,
        "low": candle.low,
        "close": candle.close,
        "volume": candle.volume,
    }


async def upsert_candles(session: AsyncSession, candles: list[Candle]) -> int:
    """Insert candles, refreshing OHLCV on `(epic, ts, resolution)` conflict.
    Idempotent — re-running with the same candles leaves the row count
    unchanged. Returns the number of candles written."""
    if not candles:
        return 0
    rows = [_candle_to_row(c) for c in candles]
    stmt = pg_insert(Price).values(rows)
    stmt = stmt.on_conflict_do_update(
        index_elements=["epic", "ts", "resolution"],
        set_={
            "open": stmt.excluded.open,
            "high": stmt.excluded.high,
            "low": stmt.excluded.low,
            "close": stmt.excluded.close,
            "volume": stmt.excluded.volume,
        },
    )
    await session.execute(stmt)
    return len(rows)


async def list_history(
    session: AsyncSession,
    epic: str,
    *,
    resolution: str = "DAY",
    limit: int | None = None,
) -> list[Price]:
    """Stored candles for one epic at one resolution, oldest first
    (chart-ready order). ``limit`` keeps only the most recent N — handy for the
    synthesizer prompt which only needs the trailing window."""
    if limit is None:
        stmt = (
            select(Price)
            .where(Price.epic == epic, Price.resolution == resolution)
            .order_by(Price.ts.asc())
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())

    # Pull the most recent `limit` rows DESC, then flip to chronological order.
    stmt = (
        select(Price)
        .where(Price.epic == epic, Price.resolution == resolution)
        .order_by(Price.ts.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(reversed(list(result.scalars().all())))


def to_candle(row: Price) -> Candle:
    return Candle(
        epic=row.epic,
        ts=row.ts,
        resolution=row.resolution,
        open=row.open,
        high=row.high,
        low=row.low,
        close=row.close,
        volume=row.volume,
    )
