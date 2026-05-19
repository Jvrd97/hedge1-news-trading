"""Integration: portfolio.list_account_snapshots ordering + `since` filter.

The dashboard equity card consumes this via `GET /api/dashboard/equity`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from src.portfolio.api import list_account_snapshots

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM account_snapshots"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM account_snapshots"))


async def _seed(
    engine: AsyncEngine, when: datetime, balance: Decimal, pnl: Decimal
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO account_snapshots"
                " (account_id, currency, balance, available, profit_loss, synced_at)"
                " VALUES (:aid, 'EUR', :b, :b, :p, :ts)"
            ),
            {"aid": "demo", "b": balance, "p": pnl, "ts": when},
        )


async def test_list_snapshots_returns_rows_oldest_first(
    test_engine: AsyncEngine,
) -> None:
    base = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    await _seed(test_engine, base + timedelta(hours=2), Decimal("1010"), Decimal("5"))
    await _seed(test_engine, base, Decimal("1000"), Decimal("0"))
    await _seed(test_engine, base + timedelta(hours=1), Decimal("1005"), Decimal("-2"))

    async with AsyncSession(test_engine) as session:
        rows = await list_account_snapshots(session)

    assert [r.balance for r in rows] == [
        Decimal("1000.0000"),
        Decimal("1005.0000"),
        Decimal("1010.0000"),
    ]
    assert all(rows[i].synced_at <= rows[i + 1].synced_at for i in range(len(rows) - 1))


async def test_list_snapshots_since_filters_window(test_engine: AsyncEngine) -> None:
    base = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
    await _seed(test_engine, base, Decimal("1000"), Decimal("0"))
    await _seed(test_engine, base + timedelta(hours=1), Decimal("1005"), Decimal("0"))
    await _seed(test_engine, base + timedelta(hours=2), Decimal("1010"), Decimal("0"))

    async with AsyncSession(test_engine) as session:
        rows = await list_account_snapshots(
            session, since=base + timedelta(minutes=30)
        )

    assert [r.balance for r in rows] == [Decimal("1005.0000"), Decimal("1010.0000")]


async def test_list_snapshots_empty_when_no_rows(test_engine: AsyncEngine) -> None:
    async with AsyncSession(test_engine) as session:
        rows = await list_account_snapshots(session)
    assert rows == []
