# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: GET /api/dashboard/chart/{candles,markers,decision}.

Boundary: testcontainers Postgres + respx-mocked Capital.com + ASGITransport.
Seeds raw rows directly so the test stays decoupled from the full LLM pipeline.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

pytestmark = pytest.mark.asyncio

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PRICES = json.loads((CASSETTES / "capital_com_prices_daily.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
PRICES_URL = f"{BASE_URL}/api/v1/prices"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


def _settings_overrides() -> dict[str, str]:
    """Override env-loaded settings so the Capital.com mock URL is used."""
    return {
        "CAPITAL_COM_API_KEY": "test-api-key",
        "CAPITAL_COM_IDENTIFIER": "user@example.com",
        "CAPITAL_COM_PASSWORD": "hunter2",
        "CAPITAL_COM_BASE_URL": BASE_URL,
    }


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
    monkeypatch: pytest.MonkeyPatch,
    test_engine: AsyncEngine,
) -> AsyncClient:  # type: ignore[type-arg]
    for key, value in _settings_overrides().items():
        monkeypatch.setenv(key, value)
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


def _mock_capital(prices_body: dict | None = None) -> respx.Route:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    body = prices_body if prices_body is not None else PRICES
    return respx.get(url__startswith=f"{PRICES_URL}/").mock(
        return_value=httpx.Response(200, json=body)
    )


# ── Seed helpers ────────────────────────────────────────────────────────────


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


async def _seed_signal(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    news_id: int,
    asset: str = "GOLD",
    tp_price: Decimal = Decimal("2100"),
    sl_price: Decimal = Decimal("1900"),
) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO signals"
                " (news_id, asset, direction, confidence,"
                " entry_offset_pct, take_profit_pct, stop_loss_pct,"
                " take_profit_price, stop_loss_price,"
                " entry_price_estimate, reasoning, clamped, created_at)"
                " VALUES (:n, :a, 'BUY', 0.8, 0, 5, 5, :tp, :sl, 2000,"
                " 'because reasons', false, now())"
                " RETURNING id"
            ),
            {"n": news_id, "a": asset, "tp": tp_price, "sl": sl_price},
        )
        return int(row.scalar_one())


async def _seed_synthesis(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    tick_id: int,
    asset: str,
    signal_id: int | None,
    direction: str | None = "BUY",
    rationale: str = "ok",
    created_at: datetime | None = None,
) -> int:
    async with engine.begin() as conn:
        row = await conn.execute(
            text(
                "INSERT INTO asset_synthesis"
                " (tick_id, asset, signal_id, direction, confidence,"
                " rationale, model, raw_response, latency_ms, cost_usd,"
                " created_at)"
                " VALUES (:t, :a, :s, :d, 0.8, :r, 'gpt', '{}'::jsonb,"
                " 100, 0.01, :ts)"
                " RETURNING id"
            ),
            {
                "t": tick_id,
                "a": asset,
                "s": signal_id,
                "d": direction,
                "r": rationale,
                "ts": created_at or datetime.now(UTC),
            },
        )
        return int(row.scalar_one())


async def _seed_classification(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    news_id: int,
    run_id: int,
    asset: str,
    direction: str = "BUY",
    confidence: Decimal = Decimal("0.8"),
) -> int:
    """Insert one news_classification row + a matching llm_calls row (so the
    chain accessor's join finds the classification). Returns classification id."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO llm_calls (news_id, model, decision, cost_usd,"
                " created_at, run_id)"
                " VALUES (:n, 'classifier', 'signal', 0.001, now(), :r)"
            ),
            {"n": news_id, "r": run_id},
        )
        row = await conn.execute(
            text(
                "INSERT INTO news_classifications"
                " (news_id, asset, direction, confidence, model,"
                " raw_response, latency_ms, cost_usd, created_at)"
                " VALUES (:n, :a, :d, :c, 'classifier', '{}'::jsonb,"
                " 50, 0.001, now())"
                " RETURNING id"
            ),
            {"n": news_id, "a": asset, "d": direction, "c": confidence},
        )
        return int(row.scalar_one())


async def _seed_trade(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    signal_id: int,
    asset: str,
    entry_ts: datetime,
    entry_price: Decimal,
    tp_price: Decimal = Decimal("0"),
    sl_price: Decimal = Decimal("0"),
    closed_at: datetime | None = None,
    closed_price: Decimal | None = None,
    status_value: str = "CONFIRMED",
) -> int:
    async with engine.begin() as conn:
        intent_id = (
            await conn.execute(
                text(
                    "INSERT INTO trade_intents"
                    " (signal_id, asset, direction, size,"
                    " take_profit_price, stop_loss_price, entry_price_estimate)"
                    " VALUES (:s, :a, 'BUY', 1, :tp, :sl, :ent)"
                    " RETURNING id"
                ),
                {"s": signal_id, "a": asset, "ent": entry_price, "tp": tp_price, "sl": sl_price},
            )
        ).scalar_one()
        row = await conn.execute(
            text(
                "INSERT INTO trades"
                " (intent_id, asset, direction, size, entry_price_estimate,"
                " take_profit_price, stop_loss_price, status,"
                " closed_at, closed_price, created_at)"
                " VALUES (:i, :a, 'BUY', 1, :ent, :tp, :sl, :st, :cat, :cp, :ets)"
                " RETURNING id"
            ),
            {
                "i": intent_id,
                "a": asset,
                "ent": entry_price,
                "tp": tp_price,
                "sl": sl_price,
                "st": status_value,
                "cat": closed_at,
                "cp": closed_price,
                "ets": entry_ts,
            },
        )
        return int(row.scalar_one())


async def _null_signal_entry_estimate(engine: AsyncEngine, signal_id: int) -> None:  # type: ignore[type-arg]
    """Force `signals.entry_price_estimate = NULL` for one row.

    Models the pre-migration-0009 legacy state — the slippage indicator must
    degrade gracefully (no crash, marker present, estimate field None)."""
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE signals SET entry_price_estimate = NULL WHERE id = :s"),
            {"s": signal_id},
        )


# ── Tests ───────────────────────────────────────────────────────────────────


@respx.mock
async def test_chart_candles_proxies_capital_with_from_to(
    client: AsyncClient,
) -> None:
    route = _mock_capital()

    response = await client.get(
        "/api/dashboard/chart/candles",
        params={
            "asset": "GOLD",
            "from": "2026-05-12T00:00:00+00:00",
            "to": "2026-05-14T00:00:00+00:00",
            "resolution": "MINUTE_15",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["asset"] == "GOLD"
    assert body["epic"] == "GOLD"
    assert body["resolution"] == "MINUTE_15"
    assert len(body["bars"]) == 3
    sent = str(route.calls.last.request.url)
    assert "resolution=MINUTE_15" in sent
    assert "from=2026-05-12T00:00:00" in sent
    assert "to=2026-05-14T00:00:00" in sent
    # First bar: open mid = (5400 + 5402) / 2 = 5401
    assert Decimal(body["bars"][0]["open"]) == Decimal("5401")


@respx.mock
async def test_chart_candles_502_on_broker_error(client: AsyncClient) -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    respx.get(url__startswith=f"{PRICES_URL}/").mock(return_value=httpx.Response(500, text="boom"))

    response = await client.get(
        "/api/dashboard/chart/candles",
        params={
            "asset": "NOPE",
            "from": "2026-05-12T00:00:00+00:00",
            "to": "2026-05-14T00:00:00+00:00",
        },
    )
    assert response.status_code == 502


async def test_chart_markers_returns_executed_trades_with_synthesis_link(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, news_id=n1, asset="GOLD")
    syn1 = await _seed_synthesis(test_engine, tick_id=run_id, asset="GOLD", signal_id=s1)
    closed_trade = await _seed_trade(
        test_engine,
        signal_id=s1,
        asset="GOLD",
        entry_ts=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        entry_price=Decimal("2000"),
        tp_price=Decimal("2100"),
        sl_price=Decimal("1900"),
        closed_at=datetime(2026, 5, 1, 13, 0, tzinfo=UTC),
        closed_price=Decimal("2050"),
    )
    # Open trade: another signal+synthesis on a second run, no close yet
    run_id_2 = await _seed_run(test_engine, datetime(2026, 5, 1, 13, 0, tzinfo=UTC))
    n2 = await _seed_news(test_engine, 2)
    s2 = await _seed_signal(test_engine, news_id=n2, asset="GOLD")
    syn2 = await _seed_synthesis(test_engine, tick_id=run_id_2, asset="GOLD", signal_id=s2)
    open_trade = await _seed_trade(
        test_engine,
        signal_id=s2,
        asset="GOLD",
        entry_ts=datetime(2026, 5, 1, 14, 0, tzinfo=UTC),
        entry_price=Decimal("2010"),
        tp_price=Decimal("2110"),
        sl_price=Decimal("1910"),
    )

    response = await client.get(
        "/api/dashboard/chart/markers",
        params={
            "asset": "GOLD",
            "from": "2026-05-01T00:00:00+00:00",
            "to": "2026-05-02T00:00:00+00:00",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["asset"] == "GOLD"
    markers = body["markers"]
    assert len(markers) == 2
    by_id = {m["trade_id"]: m for m in markers}
    assert by_id[closed_trade]["synthesis_id"] == syn1
    assert Decimal(by_id[closed_trade]["exit_price"]) == Decimal("2050")
    # SL/TP from the broker-confirmed trade row.
    assert Decimal(by_id[closed_trade]["tp_price"]) == Decimal("2100")
    assert Decimal(by_id[closed_trade]["sl_price"]) == Decimal("1900")
    # The signal's LLM-emitted estimate (seeded as 2000 in _seed_signal).
    assert Decimal(by_id[closed_trade]["signal_entry_price_estimate"]) == Decimal("2000")
    assert by_id[open_trade]["synthesis_id"] == syn2
    assert by_id[open_trade]["exit_ts"] is None
    assert by_id[open_trade]["exit_price"] is None
    assert Decimal(by_id[open_trade]["tp_price"]) == Decimal("2110")
    assert Decimal(by_id[open_trade]["sl_price"]) == Decimal("1910")


async def test_chart_markers_handle_null_signal_entry_estimate(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """Legacy signal with NULL `entry_price_estimate` still produces a marker —
    `signal_entry_price_estimate` comes back null and no other fields crash."""
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, news_id=n1, asset="GOLD")
    await _null_signal_entry_estimate(test_engine, s1)
    await _seed_synthesis(test_engine, tick_id=run_id, asset="GOLD", signal_id=s1)
    await _seed_trade(
        test_engine,
        signal_id=s1,
        asset="GOLD",
        entry_ts=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        entry_price=Decimal("2000"),
        tp_price=Decimal("2100"),
        sl_price=Decimal("1900"),
    )

    response = await client.get(
        "/api/dashboard/chart/markers",
        params={
            "asset": "GOLD",
            "from": "2026-05-01T00:00:00+00:00",
            "to": "2026-05-02T00:00:00+00:00",
        },
    )
    assert response.status_code == 200
    markers = response.json()["markers"]
    assert len(markers) == 1
    assert markers[0]["signal_entry_price_estimate"] is None
    assert Decimal(markers[0]["tp_price"]) == Decimal("2100")
    assert Decimal(markers[0]["sl_price"]) == Decimal("1900")


async def test_chart_markers_filters_to_asset_and_window(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, news_id=n1, asset="GOLD")
    await _seed_synthesis(test_engine, tick_id=run_id, asset="GOLD", signal_id=s1)
    # Outside the window — should be filtered out
    await _seed_trade(
        test_engine,
        signal_id=s1,
        asset="GOLD",
        entry_ts=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
        entry_price=Decimal("2000"),
    )

    response = await client.get(
        "/api/dashboard/chart/markers",
        params={
            "asset": "GOLD",
            "from": "2026-05-01T00:00:00+00:00",
            "to": "2026-05-02T00:00:00+00:00",
        },
    )
    assert response.status_code == 200
    assert response.json()["markers"] == []


async def test_chart_decision_returns_synthesis_and_trade(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(
        test_engine,
        news_id=n1,
        asset="GOLD",
        tp_price=Decimal("2100"),
        sl_price=Decimal("1900"),
    )
    syn = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="GOLD",
        signal_id=s1,
        rationale="strong buy",
    )
    await _seed_trade(
        test_engine,
        signal_id=s1,
        asset="GOLD",
        entry_ts=datetime(2026, 5, 1, 12, 0, tzinfo=UTC),
        entry_price=Decimal("2000"),
        closed_at=datetime(2026, 5, 1, 13, 0, tzinfo=UTC),
        closed_price=Decimal("2050"),
    )

    response = await client.get(f"/api/dashboard/chart/decision/{syn}")
    assert response.status_code == 200
    body = response.json()
    assert body["synthesis"]["synthesis_id"] == syn
    assert body["synthesis"]["direction"] == "BUY"
    assert body["synthesis"]["rationale"] == "strong buy"
    assert Decimal(body["synthesis"]["take_profit_price"]) == Decimal("2100")
    assert Decimal(body["synthesis"]["stop_loss_price"]) == Decimal("1900")
    assert body["synthesis"]["reasoning"] == "because reasons"
    assert body["trade"] is not None
    assert Decimal(body["trade"]["entry_price"]) == Decimal("2000")
    assert Decimal(body["trade"]["exit_price"]) == Decimal("2050")
    # P&L = (2050 - 2000) * 1 * 1 = 50 (BUY)
    assert Decimal(body["trade"]["pnl"]) == Decimal("50")


async def test_chart_decision_returns_trade_null_for_none_synthesis(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    syn = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="GOLD",
        signal_id=None,
        direction=None,
    )

    response = await client.get(f"/api/dashboard/chart/decision/{syn}")
    assert response.status_code == 200
    body = response.json()
    assert body["synthesis"]["signal_id"] is None
    assert body["trade"] is None


async def test_chart_decision_404_for_unknown_id(client: AsyncClient) -> None:
    response = await client.get("/api/dashboard/chart/decision/99999")
    assert response.status_code == 404


async def test_chart_markers_returns_rejected_syntheses_in_window(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """NONE-direction syntheses (no signal_id) appear in the `rejected` array,
    filtered to asset+window. Out-of-window NONEs stay out."""
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    in_window = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="GOLD",
        signal_id=None,
        direction=None,
        rationale="not actionable",
        created_at=datetime(2026, 5, 1, 12, 30, tzinfo=UTC),
    )
    # Different asset — should be filtered out.
    await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="OIL_CRUDE",
        signal_id=None,
        direction=None,
        created_at=datetime(2026, 5, 1, 12, 30, tzinfo=UTC),
    )
    # Outside window — should be filtered out.
    other_run = await _seed_run(test_engine, datetime(2026, 4, 1, 12, 0, tzinfo=UTC))
    await _seed_synthesis(
        test_engine,
        tick_id=other_run,
        asset="GOLD",
        signal_id=None,
        direction=None,
        created_at=datetime(2026, 4, 1, 12, 0, tzinfo=UTC),
    )

    response = await client.get(
        "/api/dashboard/chart/markers",
        params={
            "asset": "GOLD",
            "from": "2026-05-01T00:00:00+00:00",
            "to": "2026-05-02T00:00:00+00:00",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["markers"] == []
    rejected = body["rejected"]
    assert len(rejected) == 1
    assert rejected[0]["synthesis_id"] == in_window
    assert rejected[0]["direction"] is None
    assert rejected[0]["asset"] == "GOLD"


async def test_chart_decision_returns_chain_news_and_classifications(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """Decision endpoint hydrates the news + classifications the synthesizer
    saw. Filters on (run_id, asset) so unrelated rows in the same run don't
    leak in."""
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    n2 = await _seed_news(test_engine, 2)
    # Different-asset news in the same run — must NOT leak.
    n_other = await _seed_news(test_engine, 3)
    s1 = await _seed_signal(test_engine, news_id=n1, asset="GOLD")
    syn = await _seed_synthesis(
        test_engine,
        tick_id=run_id,
        asset="GOLD",
        signal_id=s1,
        rationale="strong buy",
    )
    c1 = await _seed_classification(
        test_engine, news_id=n1, run_id=run_id, asset="GOLD"
    )
    c2 = await _seed_classification(
        test_engine, news_id=n2, run_id=run_id, asset="GOLD"
    )
    await _seed_classification(
        test_engine, news_id=n_other, run_id=run_id, asset="OIL_CRUDE"
    )

    response = await client.get(f"/api/dashboard/chart/decision/{syn}")
    assert response.status_code == 200
    body = response.json()
    assert {row["id"] for row in body["classifications"]} == {c1, c2}
    assert {row["id"] for row in body["news"]} == {n1, n2}


async def test_chart_decision_chain_for_none_synthesis(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """NONE synthesis still surfaces news + classifications; `trade` is null."""
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    syn = await _seed_synthesis(
        test_engine, tick_id=run_id, asset="GOLD", signal_id=None, direction=None
    )
    await _seed_classification(
        test_engine, news_id=n1, run_id=run_id, asset="GOLD"
    )

    response = await client.get(f"/api/dashboard/chart/decision/{syn}")
    assert response.status_code == 200
    body = response.json()
    assert body["trade"] is None
    assert body["synthesis"]["signal_id"] is None
    assert len(body["classifications"]) == 1
    assert len(body["news"]) == 1


async def test_chart_decision_chain_for_signal_without_trade(
    client: AsyncClient, test_engine: AsyncEngine
) -> None:
    """Synthesis produced a signal but the signal never reached execution —
    `trade` is null, the rest of the chain is populated."""
    run_id = await _seed_run(test_engine, datetime(2026, 5, 1, 12, 0, tzinfo=UTC))
    n1 = await _seed_news(test_engine, 1)
    s1 = await _seed_signal(test_engine, news_id=n1, asset="GOLD")
    syn = await _seed_synthesis(
        test_engine, tick_id=run_id, asset="GOLD", signal_id=s1
    )
    await _seed_classification(test_engine, news_id=n1, run_id=run_id, asset="GOLD")

    response = await client.get(f"/api/dashboard/chart/decision/{syn}")
    assert response.status_code == 200
    body = response.json()
    assert body["trade"] is None
    assert body["synthesis"]["signal_id"] == s1
    assert len(body["classifications"]) == 1
