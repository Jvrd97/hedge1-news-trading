"""Integration: a FAILED trade does NOT occupy the active-per-asset slot.

Boundary: testcontainers Postgres. No HTTP. Once a trade is FAILED, a fresh
active trade for the same asset is allowed (the partial-unique predicate
excludes FAILED rows).
"""

from __future__ import annotations

from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.execution import repo
from src.execution.api import create_trade_intent
from src.execution.enums import TradeStatus
from src.execution.models import Trade
from src.execution.schemas import TradeIntentDTO


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM signals",
        "DELETE FROM news",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


async def _seed_signal(engine: AsyncEngine, *, url_hash: str) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        news_id = (
            await conn.execute(
                text(
                    "INSERT INTO news"
                    " (uuid_from_elements, url_hash, url, title, snippet,"
                    " source, published_at, fetched_at)"
                    " VALUES (:h, :h, 'https://e.com/n', 't', '', 'reuters', now(), now())"
                    " RETURNING id"
                ),
                {"h": url_hash},
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence, entry_offset_pct,"
                    "  take_profit_pct, stop_loss_pct, reasoning, clamped, created_at)"
                    " VALUES (:nid, 'SPY', 'BUY', 0.8, 0.2, 1.5, 1.0, 'r', false, now())"
                    " RETURNING id"
                ),
                {"nid": news_id},
            )
        ).scalar_one()
    return int(signal_id)


async def _intent(engine: AsyncEngine, *, url_hash: str) -> TradeIntentDTO:  # type: ignore[type-arg]
    signal_id = await _seed_signal(engine, url_hash=url_hash)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        return await create_trade_intent(
            session,
            signal_id=signal_id,
            asset="SPY",
            direction="BUY",
            size=Decimal("1.0"),
            take_profit_price=Decimal("5500.0"),
            stop_loss_price=Decimal("5400.0"),
            entry_price_estimate=Decimal("5441.0"),
        )


async def test_failed_trade_does_not_block_a_new_active_trade(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    intent_a = await _intent(test_engine, url_hash="a" * 64)
    intent_b = await _intent(test_engine, url_hash="b" * 64)

    # First trade goes PENDING -> FAILED.
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        trade_a = await repo.insert_trade(
            session, intent=intent_a, status=TradeStatus.PENDING
        )
        await session.commit()
        trade_a.status = TradeStatus.FAILED.value
        await session.commit()

    # A new active trade for the same asset is now allowed — no IntegrityError.
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        await repo.insert_trade(session, intent=intent_b, status=TradeStatus.PENDING)
        await session.commit()

    async with AsyncSession(test_engine) as session:
        trades = list((await session.execute(select(Trade))).scalars())
    assert len(trades) == 2
    statuses = {t.status for t in trades}
    assert statuses == {TradeStatus.FAILED.value, TradeStatus.PENDING.value}
