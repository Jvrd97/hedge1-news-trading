# [review:need-review] integ-tests-misc
# summary: integration — the credentials resource (broker pair + Currents key)
# refuses an ungated deployment, treats a blank field as "leave it alone", and
# never lets a value reach the response body or the log.
"""Integration: `/api/settings/credentials` against the real application.

Boundary: `create_app()` behind an ASGITransport client and a real database,
with the gate and the master key supplied through the process environment the
way a deployment supplies them. The unit suite covers masking and the
stored-else-env rule; this file covers what an operator can actually reach.

What these lock down:
  * both reads and writes answer 403 while Basic Auth is off — a form that
    writes live broker credentials is not served to an anonymous caller
  * a blank field in `PUT` leaves the stored value standing, because the form
    posts all five every time and an unrelated edit must not wipe the broker pair
  * erasing is a separate, explicit field rather than a side effect of blankness
  * setting and clearing the same name is refused instead of guessed at
  * no response body and no log record ever carries a credential value
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterator

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from src.shared.config import get_settings
from src.shared.crypto import generate_master_key
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

USER = "operator"
PASSWORD = "correct-horse-battery-staple"
AUTH = (USER, PASSWORD)

CREDENTIALS_ROUTE = "/api/settings/credentials"

# Distinctive enough that a substring search for it cannot match by accident,
# and long enough that masking has a head to actually elide.
BROKER_KEY = "capital-live-key-ZZZQQQ-9f31c7d5e2b8"
NEWS_KEY = "currents-XXXWWW-4a1d9e6b3c07"


def _clear_caches() -> None:
    """Settings and the engine are process-cached; both carry env we rewrite."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_settings(database_url: str) -> Iterator[None]:
    """Leave neither credentialed Settings nor a master key behind."""
    del database_url  # ordering only: the container must exist before Settings
    _clear_caches()
    yield
    _clear_caches()


@pytest_asyncio.fixture(autouse=True)
async def _empty_credentials_table(database_url: str) -> AsyncIterator[None]:
    """Start every test on an empty row.

    Each test mints its own master key, so a row left by the previous one is
    ciphertext nothing here can read — the resource would answer 503 about a
    rotated key instead of the behaviour under test.
    """
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM api_credentials"))
        yield
        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM api_credentials"))
    finally:
        await engine.dispose()


@pytest.fixture
def master_key(monkeypatch: pytest.MonkeyPatch) -> str:
    """A real Fernet key: encryption is the one thing these tests never fake."""
    key = generate_master_key()
    monkeypatch.setenv("CREDENTIALS_MASTER_KEY", key)
    return key


@pytest.fixture
def open_app(monkeypatch: pytest.MonkeyPatch, master_key: str) -> FastAPI:
    """A deployment with the gate off — what `make dev` runs."""
    del master_key
    monkeypatch.setenv("BASIC_AUTH_USER", "")
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "")
    _clear_caches()
    return create_app()


@pytest.fixture
def gated_app(monkeypatch: pytest.MonkeyPatch, master_key: str) -> FastAPI:
    del master_key
    monkeypatch.setenv("BASIC_AUTH_USER", USER)
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", PASSWORD)
    _clear_caches()
    return create_app()


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    )


@pytest.fixture
async def gated_client(gated_app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with _client(gated_app) as client:
        yield client


def _named(body: dict[str, object], name: str) -> dict[str, object]:
    """The one credential entry `name` refers to."""
    entries = body["credentials"]
    assert isinstance(entries, list)
    match = [e for e in entries if e["name"] == name]
    assert match, f"{name} missing from the panel"
    return match[0]


# ── the gate ────────────────────────────────────────────────────────────────


async def test_reading_credentials_is_refused_while_the_gate_is_off(
    open_app: FastAPI,
) -> None:
    async with _client(open_app) as client:
        response = await client.get(CREDENTIALS_ROUTE)

    assert response.status_code == 403


async def test_writing_credentials_is_refused_while_the_gate_is_off(
    open_app: FastAPI,
) -> None:
    async with _client(open_app) as client:
        response = await client.put(
            CREDENTIALS_ROUTE, json={"values": {"current_api_key": NEWS_KEY}}
        )

    assert response.status_code == 403


async def test_verifying_a_credential_is_refused_while_the_gate_is_off(
    open_app: FastAPI,
) -> None:
    """The verify button talks to a provider; it is gated with the rest."""
    async with _client(open_app) as client:
        response = await client.post(f"{CREDENTIALS_ROUTE}/current_api_key/verify")

    assert response.status_code == 403


# ── blank means "leave it alone" ────────────────────────────────────────────


async def test_a_blank_field_leaves_the_stored_value_standing(
    gated_client: AsyncClient,
) -> None:
    """The compatibility promise the whole form rests on."""
    await gated_client.put(
        CREDENTIALS_ROUTE,
        json={"values": {"capital_com_api_key": BROKER_KEY}},
        auth=AUTH,
    )

    after = await gated_client.put(
        CREDENTIALS_ROUTE,
        json={"values": {"capital_com_api_key": "", "current_api_key": NEWS_KEY}},
        auth=AUTH,
    )

    assert after.status_code == 200
    broker = _named(after.json(), "capital_com_api_key")
    assert broker["is_set"] is True
    assert broker["source"] == "database"


async def test_erasing_takes_an_explicit_field(gated_client: AsyncClient) -> None:
    await gated_client.put(
        CREDENTIALS_ROUTE,
        json={"values": {"current_api_key": NEWS_KEY}},
        auth=AUTH,
    )

    after = await gated_client.put(
        CREDENTIALS_ROUTE, json={"clear": ["current_api_key"]}, auth=AUTH
    )

    assert after.status_code == 200
    assert _named(after.json(), "current_api_key")["source"] != "database"


async def test_setting_and_clearing_one_name_is_refused(
    gated_client: AsyncClient,
) -> None:
    """Guessing which half was meant would eventually guess wrong."""
    response = await gated_client.put(
        CREDENTIALS_ROUTE,
        json={
            "values": {"current_api_key": NEWS_KEY},
            "clear": ["current_api_key"],
        },
        auth=AUTH,
    )

    assert response.status_code == 422


# ── nothing leaks ───────────────────────────────────────────────────────────


async def test_the_panel_never_carries_a_value(gated_client: AsyncClient) -> None:
    await gated_client.put(
        CREDENTIALS_ROUTE,
        json={"values": {"capital_com_api_key": BROKER_KEY}},
        auth=AUTH,
    )

    response = await gated_client.get(CREDENTIALS_ROUTE, auth=AUTH)

    assert response.status_code == 200
    assert BROKER_KEY not in response.text
    # The tail is allowed — that is what a mask is — but nothing before it.
    assert BROKER_KEY[:-4] not in response.text


async def test_writing_a_credential_writes_nothing_to_the_log(
    gated_client: AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A value in a log survives the database, the masking and the gate alike."""
    with caplog.at_level(logging.DEBUG):
        await gated_client.put(
            CREDENTIALS_ROUTE,
            json={"values": {"capital_com_api_key": BROKER_KEY}},
            auth=AUTH,
        )

    assert BROKER_KEY not in caplog.text


async def test_verifying_a_credential_writes_nothing_to_the_log(
    gated_client: AsyncClient,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Including the failure path: a rejected key must not be logged either.

    The provider is faked to refuse the key, so no request leaves the test.
    """

    async def _rejects(value: str) -> bool:
        del value
        return False

    monkeypatch.setattr("src.settings.verification.verify_currents_key", _rejects)
    await gated_client.put(
        CREDENTIALS_ROUTE,
        json={"values": {"current_api_key": NEWS_KEY}},
        auth=AUTH,
    )

    with caplog.at_level(logging.DEBUG):
        response = await gated_client.post(
            f"{CREDENTIALS_ROUTE}/current_api_key/verify", auth=AUTH
        )

    assert response.status_code == 200
    assert NEWS_KEY not in caplog.text
    assert NEWS_KEY not in response.text
