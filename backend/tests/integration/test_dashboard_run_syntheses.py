# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: GET /api/dashboard/runs/{run_id}/syntheses + SignalDTO chart fields.

Both surfaces feed the chart entry points (📈 buttons on SignalsTable and the
run drill-down). Seeds raw rows directly — decoupled from the LLM pipeline.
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


# ── Seeds ───────────────────────────────────────────────────────────────────


async def _seed_run(engine: AsyncEngine, started_at: datetime) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO orchestrator_runs"
                " (started_at, finished_at, status)"
                " VALUES (:s, :s, 'completed') RETURNING id"
            ),
            {"s": started_at},
        )
        return int(row.scalar_one())


async def _seed_news(engine: AsyncEngine, idx: int) -> int:  # type: ignore[type-arg]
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


async def _seed_signal(engine: AsyncEngine, news_id: int, asset: str) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO signals"
                " (news_id, asset, direction, confidence,"
                " entry_offset_pct, take_profit_pct, stop_loss_pct,"
                " reasoning, clamped, created_at)"
                " VALUES (:n, :a, 'BUY', 0.8, 0, 5, 5, 'ok', false, now())"
                " RETURNING id"
            ),
            {"n": news_id, "a": asset},
        )
        return int(row.scalar_one())


async def _seed_synthesis(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    tick_id: int,
    asset: str,
    signal_id: int | None,
    direction: str | None = "BUY",
    created_at: datetime | None = None,
) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO asset_synthesis"
                " (tick_id, asset, signal_id, direction, confidence,"
                " rationale, model, raw_response, latency_ms, cost_usd,"
                " created_at)"
                " VALUES (:t, :a, :s, :d, 0.8, 'r', 'gpt', '{}'::jsonb,"
                " 100, 0.01, :ts)"
                " RETURNING id"
            ),
            {
                "t": tick_id,
                "a": asset,
                "s": signal_id,
                "d": direction,
                "ts": created_at or datetime.now(UTC),
            },
        )
        return int(row.scalar_one())


# ── Tests ───────────────────────────────────────────────────────────────────


async def test_run_syntheses_returns_rows_oldest_first(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, n1, "GOLD")
    syn_buy = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="GOLD",
        signal_id=s1,
        created_at=datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC),
    )
    syn_none = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="OIL_CRUDE",
        signal_id=None,
        direction=None,
        created_at=datetime(2026, 5, 1, 12, 0, 5, tzinfo=UTC),
    )

    response = await client.get(f"/api/dashboard/runs/{run_id}/syntheses")
    assert response.status_code == 200
    body = response.json()
    assert [row["synthesis_id"] for row in body] == [syn_buy, syn_none]
    assert body[0]["direction"] == "BUY"
    assert body[0]["signal_id"] == s1
    assert body[1]["direction"] is None
    assert body[1]["signal_id"] is None


async def test_run_syntheses_404_for_unknown_run(client: AsyncClient) -> None:
    response = await client.get("/api/dashboard/runs/99999/syntheses")
    assert response.status_code == 404


async def test_signals_endpoint_exposes_run_and_synthesis_ids(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, n1, "GOLD")
    syn = await _seed_synthesis(test_engine, tick_id=run_id, asset="GOLD", signal_id=s1)

    response = await client.get("/api/signals?limit=10")
    assert response.status_code == 200
    body = response.json()
    matching = next((row for row in body if row["id"] == s1), None)
    assert matching is not None
    assert matching["run_id"] == run_id
    assert matching["synthesis_id"] == syn


async def test_signal_without_synthesis_has_null_chart_fields(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """Defensive: a signal with no asset_synthesis row (legacy data) still
    serializes — run_id / synthesis_id come back null, not missing."""
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, n1, "GOLD")
    # No synthesis seeded for this signal.
    _ = Decimal  # touch import so ruff keeps Decimal usage above

    response = await client.get("/api/signals?limit=10")
    assert response.status_code == 200
    matching = next((row for row in response.json() if row["id"] == s1), None)
    assert matching is not None
    assert matching["run_id"] is None
    assert matching["synthesis_id"] is None
