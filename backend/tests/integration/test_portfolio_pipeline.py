# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""Integration: portfolio.sync_from_broker + snapshot_account + GET /api/account.

Boundary: testcontainers Postgres + respx-mocked Capital.com + ASGITransport FastAPI.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.portfolio.api import NoSnapshotError, portfolio_service_cm
from src.portfolio.models import AccountSnapshot
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
ACCOUNTS = json.loads((CASSETTES / "capital_com_accounts.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
ACCOUNTS_URL = f"{BASE_URL}/api/v1/accounts"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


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
        await conn.execute(text("DELETE FROM account_snapshots"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM account_snapshots"))


def _mock_capital() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    respx.get(ACCOUNTS_URL).mock(return_value=httpx.Response(200, json=ACCOUNTS))


# ── tests ────────────────────────────────────────────────────────────────────


@respx.mock
async def test_sync_from_broker_inserts_one_row(test_engine: AsyncEngine) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital) as svc,
    ):
        dto = await svc.sync_from_broker()

    assert dto.account_id == "12345678"
    assert dto.currency == "EUR"
    assert dto.balance == Decimal("1000.0000")
    assert dto.available == Decimal("987.5000")
    assert dto.profit_loss == Decimal("12.5000")
    assert dto.equity == Decimal("1012.5000")  # balance + profit_loss

    async with AsyncSession(test_engine) as session:
        rows = list((await session.execute(select(AccountSnapshot))).scalars())
    assert len(rows) == 1


@respx.mock
async def test_sync_from_broker_appends_each_call(test_engine: AsyncEngine) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital) as svc,
    ):
        await svc.sync_from_broker()
        await svc.sync_from_broker()
        await svc.sync_from_broker()

    async with AsyncSession(test_engine) as session:
        rows = list((await session.execute(select(AccountSnapshot))).scalars())
    assert len(rows) == 3  # append-only


@respx.mock
async def test_snapshot_account_returns_latest_by_synced_at(test_engine: AsyncEngine) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital) as svc,
    ):
        first = await svc.sync_from_broker()
        latest = await svc.sync_from_broker()
        got = await svc.snapshot_account()

    assert got.synced_at >= first.synced_at
    assert got.synced_at == latest.synced_at


async def test_snapshot_account_raises_when_empty(test_engine: AsyncEngine) -> None:
    """No need for a real CapitalClient — snapshot_account is read-only."""
    async with (
        AsyncSession(test_engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital_client=None) as svc,  # type: ignore[arg-type]
    ):
        with pytest.raises(NoSnapshotError):
            await svc.snapshot_account()


# ── /api/account endpoint ────────────────────────────────────────────────────


@respx.mock
async def test_get_account_endpoint_returns_latest_snapshot(
    test_engine: AsyncEngine, database_url: str
) -> None:
    _mock_capital()

    async with (
        CapitalClient.create(_settings()) as capital,
        AsyncSession(test_engine, expire_on_commit=False) as session,
        portfolio_service_cm(session, capital) as svc,
    ):
        await svc.sync_from_broker()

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
        response = await client.get("/api/account")

    assert response.status_code == 200
    body = response.json()
    assert body["account_id"] == "12345678"
    assert body["currency"] == "EUR"
    assert body["balance"] == "1000.0000"
    assert body["available"] == "987.5000"
    assert body["profit_loss"] == "12.5000"
    assert body["equity"] == "1012.5000"


async def test_get_account_endpoint_404_when_no_snapshot(database_url: str) -> None:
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
        response = await client.get("/api/account")

    assert response.status_code == 404


@respx.mock
async def test_post_account_sync_endpoint_persists_and_returns_snapshot(
    test_engine: AsyncEngine, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """POST /api/account/sync triggers a fresh broker sync and returns the new snapshot."""
    _mock_capital()

    # Endpoint reads creds from get_settings() — ensure the call sees our test creds.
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
        response = await client.post("/api/account/sync")

    assert response.status_code == 200
    body = response.json()
    assert body["account_id"] == "12345678"
    assert body["balance"] == "1000.0000"

    async with AsyncSession(test_engine) as session:
        rows = list((await session.execute(select(AccountSnapshot))).scalars())
    assert len(rows) == 1


@respx.mock
async def test_post_account_sync_endpoint_409_on_hedging_mode(
    test_engine: AsyncEngine, database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the broker reports hedgingMode=ON and ALLOW_HEDGING_MODE is unset, return 409."""
    PREFS_ON = json.loads((CASSETTES / "capital_com_account_prefs_hedging_on.json").read_text())
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_ON))

    monkeypatch.setenv("CAPITAL_COM_API_KEY", "test-api-key")
    monkeypatch.setenv("CAPITAL_COM_IDENTIFIER", "user@example.com")
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CAPITAL_COM_BASE_URL", BASE_URL)
    monkeypatch.setenv("ALLOW_HEDGING_MODE", "false")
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
        response = await client.post("/api/account/sync")

    assert response.status_code == 409
    assert "hedgingMode" in response.json()["detail"]
