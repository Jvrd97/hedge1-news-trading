# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: GET /api/dashboard/runs and /runs/{id} end-to-end.

Exercises the cross-module composition (orchestrator + analysis + execution)
the dashboard does to produce a per-run drill-down. Seeds raw rows directly so
the test stays decoupled from the full LLM/broker pipeline.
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
        "DELETE FROM asset_synthesis",
        "DELETE FROM signals",
        "DELETE FROM news_classifications",
        "DELETE FROM llm_calls",
        "DELETE FROM news",
        "DELETE FROM orchestrator_runs",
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
    """ASGI client wired to the testcontainer Postgres via env-cached settings."""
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


async def _seed_run(
    engine: AsyncEngine,
    *,
    started_at: datetime,
    finished_at: datetime | None,
    status: str,
    error: str | None = None,
) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO orchestrator_runs"
                " (started_at, finished_at, status, error)"
                " VALUES (:s, :f, :st, :e)"
                " RETURNING id"
            ),
            {"s": started_at, "f": finished_at, "st": status, "e": error},
        )
        return int(row.scalar_one())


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


async def _seed_llm_call(
    engine: AsyncEngine, *, news_id: int, run_id: int, cost: Decimal
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO llm_calls"
                " (news_id, model, decision, cost_usd, created_at, run_id)"
                " VALUES (:n, 'gpt-4o-mini', 'relevant', :c, now(), :r)"
            ),
            {"n": news_id, "c": cost, "r": run_id},
        )


async def _seed_signal(engine: AsyncEngine, *, news_id: int) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO signals"
                " (news_id, asset, direction, confidence,"
                " entry_offset_pct, take_profit_pct, stop_loss_pct,"
                " entry_price_estimate, reasoning, clamped, created_at)"
                " VALUES (:n, 'GOLD', 'BUY', 0.8, 0, 0, 0, 100, '', false, now())"
                " RETURNING id"
            ),
            {"n": news_id},
        )
        return int(row.scalar_one())


async def _seed_synthesis(
    engine: AsyncEngine,
    *,
    tick_id: int,
    asset: str,
    signal_id: int | None,
    cost: Decimal,
) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO asset_synthesis"
                " (tick_id, asset, signal_id, direction, confidence,"
                " rationale, model, raw_response, latency_ms, cost_usd,"
                " created_at)"
                " VALUES (:t, :a, :s, 'BUY', 0.8, '', 'gpt', '{}'::jsonb,"
                " 100, :c, now())"
            ),
            {"t": tick_id, "a": asset, "s": signal_id, "c": cost},
        )


async def _seed_trade(
    engine: AsyncEngine,
    *,
    signal_id: int,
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
                    " VALUES (:s, 'GOLD', :d, :sz, 0, 0, :ent)"
                    " RETURNING id"
                ),
                {"s": signal_id, "d": direction, "sz": size, "ent": entry},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO trades"
                " (intent_id, asset, direction, size, entry_price_estimate,"
                " take_profit_price, stop_loss_price, status,"
                " closed_at, closed_price, created_at)"
                " VALUES (:i, 'GOLD', :d, :sz, :ent, 0, 0, :st, :cat, :cp, now())"
            ),
            {
                "i": intent_id,
                "d": direction,
                "sz": size,
                "ent": entry,
                "st": status,
                "cat": closed_at,
                "cp": closed_price,
            },
        )


async def test_runs_listing_returns_newest_first(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    older = await _seed_run(
        test_engine,
        started_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        finished_at=datetime(2026, 5, 1, 12, 5, tzinfo=UTC),
        status="completed",
    )
    newer = await _seed_run(
        test_engine,
        started_at=datetime(2026, 5, 2, 12, 0, tzinfo=UTC),
        finished_at=None,
        status="running",
    )

    response = await client.get("/api/dashboard/runs")
    assert response.status_code == 200
    body = response.json()
    assert [r["id"] for r in body] == [newer, older]


async def test_run_detail_composes_three_modules(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(
        test_engine,
        started_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        finished_at=datetime(2026, 5, 1, 12, 5, tzinfo=UTC),
        status="completed",
    )
    # 2 news items processed; one filter cost 0.001, one 0.002
    n1 = await _seed_news(test_engine, 1)
    n2 = await _seed_news(test_engine, 2)
    await _seed_llm_call(test_engine, news_id=n1, run_id=run_id, cost=Decimal("0.001"))
    await _seed_llm_call(test_engine, news_id=n2, run_id=run_id, cost=Decimal("0.002"))
    # 2 syntheses: one produced a signal, one did not (NONE direction)
    s1 = await _seed_signal(test_engine, news_id=n1)
    await _seed_synthesis(
        test_engine, tick_id=run_id, asset="GOLD", signal_id=s1, cost=Decimal("0.010")
    )
    await _seed_synthesis(
        test_engine, tick_id=run_id, asset="OIL_CRUDE", signal_id=None, cost=Decimal("0.005")
    )
    # The signal becomes a closed winning trade
    await _seed_trade(
        test_engine,
        signal_id=s1,
        direction="BUY",
        size=Decimal("1"),
        entry=Decimal("100"),
        status="CONFIRMED",
        closed_at=datetime(2026, 5, 1, 13, 0, tzinfo=UTC),
        closed_price=Decimal("150"),
    )

    response = await client.get(f"/api/dashboard/runs/{run_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == run_id
    assert body["status"] == "completed"
    assert body["news_count"] == 2
    assert body["signals_count"] == 1  # only the one with signal_id IS NOT NULL
    assert body["llm_calls_count"] == 2
    # cost_usd_total = llm 0.001+0.002 + synth 0.010+0.005 = 0.018
    assert Decimal(body["cost_usd_total"]) == Decimal("0.018")
    assert body["intents_count"] == 1
    assert body["filled"] == 1
    assert body["closed"] == 1
    assert body["wins"] == 1
    assert body["losses"] == 0
    assert Decimal(body["realized"]) == Decimal("50")
    # execution_rate = 1 filled / 1 signal; win_rate = 1 win / 1 closed
    assert body["execution_rate"] == 1.0
    assert body["win_rate"] == 1.0


async def test_run_detail_404_for_unknown_id(client: AsyncClient) -> None:
    response = await client.get("/api/dashboard/runs/99999")
    assert response.status_code == 404


async def test_run_detail_handles_run_with_no_signals(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """Run that processed news but produced zero signals — rates are null,
    not divisions-by-zero. Mirrors the early-pipeline state."""
    run_id = await _seed_run(
        test_engine,
        started_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        finished_at=datetime(2026, 5, 1, 12, 5, tzinfo=UTC),
        status="completed",
    )
    n1 = await _seed_news(test_engine, 1)
    await _seed_llm_call(test_engine, news_id=n1, run_id=run_id, cost=Decimal("0.001"))

    response = await client.get(f"/api/dashboard/runs/{run_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["news_count"] == 1
    assert body["signals_count"] == 0
    assert body["execution_rate"] is None
    assert body["win_rate"] is None
