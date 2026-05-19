"""Integration: execution.realized_pnl_by_period bucketing + sign + filters.

The dashboard P&L card consumes this via `GET /api/dashboard/pnl`. Seeds a
handful of trades spanning two months and asserts:
  - direction sign is honored (BUY: +(close-entry), SELL: -(close-entry))
  - FAILED trades are excluded even when `closed_at` is stamped
  - open trades (closed_at IS NULL) are excluded
  - buckets land at month start, oldest-first
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from src.execution.api import realized_pnl_by_period

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        for stmt in (
            "DELETE FROM trades",
            "DELETE FROM trade_intents",
            "DELETE FROM signals",
            "DELETE FROM news",
        ):
            await conn.execute(text(stmt))
    yield
    async with test_engine.begin() as conn:
        for stmt in (
            "DELETE FROM trades",
            "DELETE FROM trade_intents",
            "DELETE FROM signals",
            "DELETE FROM news",
        ):
            await conn.execute(text(stmt))


async def _seed_chain(engine: AsyncEngine, idx: int) -> int:
    """Insert one news → signal → trade_intent → trade scaffold. Returns intent_id."""
    async with engine.begin() as conn:
        news_id = (
            await conn.execute(
                text(
                    "INSERT INTO news"
                    " (uuid_from_elements, url_hash, url, title, snippet,"
                    " source, published_at, fetched_at)"
                    " VALUES (:h, :h, :u, :t, '', 'test', now(), now())"
                    " RETURNING id"
                ),
                {
                    "h": str(idx).ljust(64, "x")[:64],
                    "u": f"http://example.com/{idx}",
                    "t": f"news {idx}",
                },
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence,"
                    " entry_offset_pct, take_profit_pct, stop_loss_pct,"
                    " reasoning, clamped, created_at)"
                    " VALUES (:n, 'GOLD', 'BUY', 0.8, 0, 0, 0, '', false, now())"
                    " RETURNING id"
                ),
                {"n": news_id},
            )
        ).scalar_one()
        intent_id = (
            await conn.execute(
                text(
                    "INSERT INTO trade_intents"
                    " (signal_id, asset, direction, size,"
                    " take_profit_price, stop_loss_price, entry_price_estimate)"
                    " VALUES (:s, 'GOLD', 'BUY', 1, 0, 0, 100)"
                    " RETURNING id"
                ),
                {"s": signal_id},
            )
        ).scalar_one()
        return int(intent_id)


async def _insert_trade(
    engine: AsyncEngine,
    *,
    intent_id: int,
    direction: str,
    size: Decimal,
    entry: Decimal,
    status: str,
    closed_at: datetime | None,
    closed_price: Decimal | None,
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO trades"
                " (intent_id, asset, direction, size, entry_price_estimate,"
                " take_profit_price, stop_loss_price, status,"
                " closed_at, closed_price, created_at)"
                " VALUES (:iid, 'GOLD', :dir, :sz, :ent, 0, 0, :st,"
                " :cat, :cp, now())"
            ),
            {
                "iid": intent_id,
                "dir": direction,
                "sz": size,
                "ent": entry,
                "st": status,
                "cat": closed_at,
                "cp": closed_price,
            },
        )


async def test_monthly_buckets_aggregate_with_direction_sign(
    test_engine: AsyncEngine,
) -> None:
    # March: one BUY win (+50) + one SELL win (+30) = +80
    # April: one BUY loss (-20)
    i1 = await _seed_chain(test_engine, 1)
    i2 = await _seed_chain(test_engine, 2)
    i3 = await _seed_chain(test_engine, 3)
    await _insert_trade(
        test_engine,
        intent_id=i1,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 3, 5, tzinfo=UTC),
        closed_price=Decimal("150"),
    )
    await _insert_trade(
        test_engine,
        intent_id=i2,
        direction="SELL",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 3, 20, tzinfo=UTC),
        closed_price=Decimal("70"),
    )
    await _insert_trade(
        test_engine,
        intent_id=i3,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 4, 10, tzinfo=UTC),
        closed_price=Decimal("80"),
    )

    async with AsyncSession(test_engine) as session:
        buckets = await realized_pnl_by_period(session, "month")

    assert len(buckets) == 2
    assert buckets[0].bucket_start == datetime(2026, 3, 1, tzinfo=UTC)
    assert buckets[0].realized == Decimal("80")
    assert buckets[0].wins == 2
    assert buckets[0].losses == 0
    assert buckets[0].closed == 2
    assert buckets[1].bucket_start == datetime(2026, 4, 1, tzinfo=UTC)
    assert buckets[1].realized == Decimal("-20")
    assert buckets[1].wins == 0
    assert buckets[1].losses == 1


async def test_failed_and_open_trades_excluded(test_engine: AsyncEngine) -> None:
    i1 = await _seed_chain(test_engine, 1)
    i2 = await _seed_chain(test_engine, 2)
    i3 = await _seed_chain(test_engine, 3)
    # FAILED with broker close stamp — still excluded
    await _insert_trade(
        test_engine,
        intent_id=i1,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="FAILED",
        closed_at=datetime(2026, 3, 5, tzinfo=UTC),
        closed_price=Decimal("99"),
    )
    # Open
    await _insert_trade(
        test_engine,
        intent_id=i2,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=None,
        closed_price=None,
    )
    # Real closed win
    await _insert_trade(
        test_engine,
        intent_id=i3,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 3, 15, tzinfo=UTC),
        closed_price=Decimal("110"),
    )

    async with AsyncSession(test_engine) as session:
        buckets = await realized_pnl_by_period(session, "month")

    assert len(buckets) == 1
    assert buckets[0].realized == Decimal("10")
    assert buckets[0].closed == 1


async def test_year_grain_collapses_months(test_engine: AsyncEngine) -> None:
    i1 = await _seed_chain(test_engine, 1)
    i2 = await _seed_chain(test_engine, 2)
    await _insert_trade(
        test_engine,
        intent_id=i1,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 3, 5, tzinfo=UTC),
        closed_price=Decimal("150"),
    )
    await _insert_trade(
        test_engine,
        intent_id=i2,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 8, 5, tzinfo=UTC),
        closed_price=Decimal("90"),
    )

    async with AsyncSession(test_engine) as session:
        buckets = await realized_pnl_by_period(session, "year")

    assert len(buckets) == 1
    assert buckets[0].bucket_start == datetime(2026, 1, 1, tzinfo=UTC)
    assert buckets[0].realized == Decimal("40")
    assert buckets[0].closed == 2


async def test_empty_when_no_closed_trades(test_engine: AsyncEngine) -> None:
    async with AsyncSession(test_engine) as session:
        buckets = await realized_pnl_by_period(session, "month")
    assert buckets == []
