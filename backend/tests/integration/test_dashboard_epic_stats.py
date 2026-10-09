# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: GET /api/dashboard/epics/{epic}/stats + /signals.

Verifies the cross-module composition (analysis + execution) for per-epic
drill-down. Seeds raw rows so the test stays decoupled from the LLM/broker
pipeline.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _truncate(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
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


@pytest_asyncio.fixture
async def client(
    test_engine: AsyncEngine,
) -> AsyncClient:  # type: ignore[type-arg]
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as c:
        yield c


async def _seed_news(engine: AsyncEngine, idx: int) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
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
        return int(row.scalar_one())


async def _seed_signal(engine: AsyncEngine, *, news_id: int, epic: str) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO signals"
                " (news_id, asset, direction, confidence,"
                " entry_offset_pct, take_profit_pct, stop_loss_pct,"
                " entry_price_estimate, reasoning, clamped, created_at)"
                " VALUES (:n, :a, 'BUY', 0.8, 0, 0, 0, 100, '', false, now())"
                " RETURNING id"
            ),
            {"n": news_id, "a": epic},
        )
        return int(row.scalar_one())


async def _seed_trade(
    engine: AsyncEngine,
    *,
    signal_id: int,
    epic: str,
    direction: str,
    size: Decimal,
    entry: Decimal,
    status: str,
    closed_at: datetime | None,
    closed_price: Decimal | None,
) -> None:
    async with engine.begin() as conn:
        intent_id = (
            await conn.execute(
                text(
                    "INSERT INTO trade_intents"
                    " (signal_id, asset, direction, size,"
                    " take_profit_price, stop_loss_price, entry_price_estimate)"
                    " VALUES (:s, :a, :d, :sz, 0, 0, :ent)"
                    " RETURNING id"
                ),
                {"s": signal_id, "a": epic, "d": direction, "sz": size, "ent": entry},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO trades"
                " (intent_id, asset, direction, size, entry_price_estimate,"
                " take_profit_price, stop_loss_price, status,"
                " closed_at, closed_price, created_at)"
                " VALUES (:i, :a, :d, :sz, :ent, 0, 0, :st, :cat, :cp, now())"
            ),
            {
                "i": intent_id,
                "a": epic,
                "d": direction,
                "sz": size,
                "ent": entry,
                "st": status,
                "cat": closed_at,
                "cp": closed_price,
            },
        )


async def test_epic_stats_composes_signals_with_trades(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    # GOLD: 3 signals → 2 filled (1 win €50, 1 loss €20), 1 not yet filled.
    # OIL_CRUDE: 1 signal → 0 filled.
    n1 = await _seed_news(test_engine, 1)
    n2 = await _seed_news(test_engine, 2)
    n3 = await _seed_news(test_engine, 3)
    n4 = await _seed_news(test_engine, 4)
    s_gold_win = await _seed_signal(test_engine, news_id=n1, epic="GOLD")
    s_gold_loss = await _seed_signal(test_engine, news_id=n2, epic="GOLD")
    await _seed_signal(test_engine, news_id=n3, epic="GOLD")
    await _seed_signal(test_engine, news_id=n4, epic="OIL_CRUDE")
    await _seed_trade(
        test_engine,
        signal_id=s_gold_win,
        epic="GOLD",
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        closed_price=Decimal("150"),
    )
    await _seed_trade(
        test_engine,
        signal_id=s_gold_loss,
        epic="GOLD",
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 5, 2, 12, 0, tzinfo=UTC),
        closed_price=Decimal("80"),
    )

    r = await client.get("/api/dashboard/epics/GOLD/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["epic"] == "GOLD"
    assert body["signals_count"] == 3
    assert body["intents_count"] == 2
    assert body["filled"] == 2
    assert body["closed"] == 2
    assert body["wins"] == 1
    assert body["losses"] == 1
    assert Decimal(body["realized"]) == Decimal("30")  # +50 + -20
    # 2 filled / 3 signals
    assert body["execution_rate"] == pytest.approx(2 / 3)
    assert body["win_rate"] == 0.5

    # OIL_CRUDE: signals but no trades → execution_rate=0, win_rate=None
    r2 = await client.get("/api/dashboard/epics/OIL_CRUDE/stats")
    body2 = r2.json()
    assert body2["signals_count"] == 1
    assert body2["filled"] == 0
    assert body2["execution_rate"] == 0.0
    assert body2["win_rate"] is None


async def test_epic_stats_empty_for_unseen_epic(client: AsyncClient) -> None:
    """Unknown epic returns zeros, not 404 — the UI keeps rendering the card."""
    r = await client.get("/api/dashboard/epics/UNKNOWN/stats")
    assert r.status_code == 200
    body = r.json()
    assert body["signals_count"] == 0
    assert body["filled"] == 0
    assert body["execution_rate"] is None
    assert body["win_rate"] is None


async def test_epic_signals_filters_by_asset(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    n1 = await _seed_news(test_engine, 1)
    n2 = await _seed_news(test_engine, 2)
    n3 = await _seed_news(test_engine, 3)
    await _seed_signal(test_engine, news_id=n1, epic="GOLD")
    await _seed_signal(test_engine, news_id=n2, epic="GOLD")
    await _seed_signal(test_engine, news_id=n3, epic="OIL_CRUDE")

    r = await client.get("/api/dashboard/epics/GOLD/signals")
    assert r.status_code == 200
    body = r.json()
    assert len(body) == 2
    assert all(sig["asset"] == "GOLD" for sig in body)
