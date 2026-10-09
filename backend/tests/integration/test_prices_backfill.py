# [review:need-review] run11-03-price-precision
# summary: backfill integration test; price assertions follow Numeric(28,12) and
# a sub-cent instrument now round-trips without loss.
"""Integration: prices.backfill + repo upsert + GET /api/prices/{epic}/history.

Boundary: testcontainers Postgres + respx-mocked Capital.com + ASGITransport FastAPI.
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
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.prices.api import prices_service_cm
from src.prices.models import Price
from src.prices.repo import upsert_candles
from src.prices.schemas import Candle
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PRICES = json.loads((CASSETTES / "capital_com_prices_daily.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
PRICES_URL = f"{BASE_URL}/api/v1/prices"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

_TRACKED_EPICS = ("US500", "GOLD", "OIL_CRUDE")
_BARS_PER_EPIC = len(PRICES["prices"])


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
    )


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM prices"))
        # Backfill now reads the watch list from capital_com_epics rather
        # than a hardcoded tuple. Reset the whitelist to exactly the three
        # epics this suite mocks — other suites leave rows behind (EURUSD etc.)
        # and a stray row would trigger an unmocked Capital.com request.
        await conn.execute(text("DELETE FROM capital_com_epics"))
        await conn.execute(
            text(
                "INSERT INTO capital_com_epics (epic, tradeable) VALUES"
                " ('US500', true), ('GOLD', true), ('OIL_CRUDE', true)"
            )
        )
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM prices"))


def _mock_capital() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    for epic in _TRACKED_EPICS:
        respx.get(url__startswith=f"{PRICES_URL}/{epic}").mock(
            return_value=httpx.Response(200, json=PRICES)
        )


async def _row_count(engine: AsyncEngine) -> int:  # type: ignore[type-arg]
    async with AsyncSession(engine) as session:
        return int((await session.execute(select(func.count()).select_from(Price))).scalar_one())


# ── backfill ─────────────────────────────────────────────────────────────────


@respx.mock
async def test_backfill_inserts_candles_for_every_tracked_epic(test_engine: AsyncEngine) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        written = await svc.backfill()

    assert set(written) == set(_TRACKED_EPICS)
    assert all(count == _BARS_PER_EPIC for count in written.values())
    assert await _row_count(test_engine) == _BARS_PER_EPIC * len(_TRACKED_EPICS)


@respx.mock
async def test_backfill_is_idempotent_no_duplicate_rows(test_engine: AsyncEngine) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        await svc.backfill()
        await svc.backfill()

    assert await _row_count(test_engine) == _BARS_PER_EPIC * len(_TRACKED_EPICS)


# ── repo upsert ──────────────────────────────────────────────────────────────


async def test_upsert_same_epic_ts_twice_keeps_one_row_with_refreshed_values(
    test_engine: AsyncEngine,
) -> None:
    first = Candle(
        epic="US500",
        ts=datetime(2026, 5, 14, tzinfo=UTC),
        resolution="DAY",
        open=Decimal("100"),
        high=Decimal("110"),
        low=Decimal("90"),
        close=Decimal("105"),
        volume=Decimal("1000"),
    )
    refreshed = Candle(
        epic="US500",
        ts=datetime(2026, 5, 14, tzinfo=UTC),
        resolution="DAY",
        open=Decimal("200"),
        high=Decimal("210"),
        low=Decimal("190"),
        close=Decimal("205"),
        volume=Decimal("2000"),
    )

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        await upsert_candles(session, [first])
        await session.commit()
        await upsert_candles(session, [refreshed])
        await session.commit()

    async with AsyncSession(test_engine) as session:
        rows = list((await session.execute(select(Price))).scalars())

    assert len(rows) == 1
    assert rows[0].close == Decimal("205.0000")
    assert rows[0].volume == Decimal("2000.0000")


async def test_sub_cent_instrument_round_trips_without_rounding_to_zero(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """BTTUSD trades at ~2.844E-7. Numeric(18,4) stored that as 0.0000, which
    then read downstream as a free asset with a flat price history."""
    close = Decimal("0.000000284400")
    candle = Candle(
        epic="BTTUSD",
        ts=datetime(2026, 5, 14, tzinfo=UTC),
        resolution="DAY",
        open=Decimal("0.000000283100"),
        high=Decimal("0.000000291700"),
        low=Decimal("0.000000280500"),
        close=close,
        volume=Decimal("123456789.000000000000"),
    )

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        await upsert_candles(session, [candle])
        await session.commit()

    async with AsyncSession(test_engine) as session:
        stored = (
            await session.execute(select(Price).where(Price.epic == "BTTUSD"))
        ).scalar_one()

    assert stored.close == close
    assert stored.close > Decimal("0")
    assert stored.high > stored.low


# ── GET /api/prices/{epic}/history ───────────────────────────────────────────


@respx.mock
async def test_history_endpoint_returns_candle_dtos(
    test_engine: AsyncEngine, database_url: str
) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        await svc.backfill()

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get("/api/prices/US500/history")

    assert response.status_code == 200
    body = response.json()
    assert len(body) == _BARS_PER_EPIC
    # oldest first; ts is ISO 8601 datetime with UTC offset
    assert [c["ts"] for c in body] == [
        "2026-05-12T00:00:00+00:00",
        "2026-05-13T00:00:00+00:00",
        "2026-05-14T00:00:00+00:00",
    ]
    first = body[0]
    assert first["epic"] == "US500"
    assert first["resolution"] == "DAY"
    # mid of bid 5400 / ask 5402
    assert first["open"] == "5401.000000000000"
    assert first["close"] == "5451.000000000000"
    assert first["volume"] == "10000.000000000000"


async def test_history_endpoint_empty_array_for_unknown_epic(database_url: str) -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get("/api/prices/NOPE/history")

    assert response.status_code == 200
    assert response.json() == []


# ── POST /api/prices/backfill ────────────────────────────────────────────────


@respx.mock
async def test_backfill_endpoint_persists_and_reports_per_epic_counts(
    test_engine: AsyncEngine, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_capital()

    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.post("/api/prices/backfill")

    assert response.status_code == 200
    assert response.json() == {
        "written": {epic: _BARS_PER_EPIC for epic in _TRACKED_EPICS}
    }
    assert await _row_count(test_engine) == _BARS_PER_EPIC * len(_TRACKED_EPICS)


# ── intraday (HOUR resolution) ───────────────────────────────────────────────


@respx.mock
async def test_hour_and_day_backfill_coexist_without_unique_violation(
    test_engine: AsyncEngine,
) -> None:
    """UNIQUE(epic, ts, resolution) lets us store HOUR and DAY bars for the
    same epic/ts pair side by side."""
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        await svc.backfill(resolution="DAY")
        await svc.backfill(resolution="HOUR")

    # Each backfill writes _BARS_PER_EPIC rows per epic; HOUR rows have a
    # different resolution so they coexist with DAY rows.
    assert await _row_count(test_engine) == 2 * _BARS_PER_EPIC * len(_TRACKED_EPICS)


@respx.mock
async def test_get_history_filters_by_resolution_and_respects_limit(
    test_engine: AsyncEngine,
) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        await svc.backfill(resolution="DAY")
        await svc.backfill(resolution="HOUR")
        hour_recent = await svc.get_history("US500", resolution="HOUR", limit=2)
        hour_all = await svc.get_history("US500", resolution="HOUR")
        day_all = await svc.get_history("US500", resolution="DAY")

    assert len(hour_recent) == 2
    # limit returns the most recent N in chronological order
    assert [c.ts for c in hour_recent] == [
        datetime(2026, 5, 13, tzinfo=UTC),
        datetime(2026, 5, 14, tzinfo=UTC),
    ]
    assert all(c.resolution == "HOUR" for c in hour_all)
    assert all(c.resolution == "DAY" for c in day_all)
    assert len(hour_all) == _BARS_PER_EPIC
    assert len(day_all) == _BARS_PER_EPIC


@respx.mock
async def test_history_endpoint_serves_intraday_with_resolution_query(
    test_engine: AsyncEngine, database_url: str
) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        prices_service_cm(session, capital) as svc,
    ):
        await svc.backfill(resolution="HOUR")

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get(
            "/api/prices/US500/history", params={"resolution": "HOUR", "limit": 2}
        )

    assert response.status_code == 200
    body = response.json()
    assert len(body) == 2
    assert all(c["resolution"] == "HOUR" for c in body)
    # most recent 2, oldest first
    assert [c["ts"] for c in body] == [
        "2026-05-13T00:00:00+00:00",
        "2026-05-14T00:00:00+00:00",
    ]
