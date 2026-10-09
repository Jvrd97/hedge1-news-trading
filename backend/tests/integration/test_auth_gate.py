# [review:need-review] auth-01
# summary: integration — the real application behind the gate: transparent on
# empty credentials, 401 on configured ones, /api/health open either way.
"""Integration: the Basic Auth gate on the application `web/main.py` builds.

Boundary: the real `create_app()` behind an ASGITransport client, credentials
supplied through the process environment the way a deployment supplies them.
The unit suite covers the decision; this file covers the wiring — that the
dependency reaches routes nobody registered it on.

What these lock down:
  * with no credentials configured the app answers exactly as it does today
  * with credentials configured an anonymous `/api/*` call is 401 + challenge
  * the right credentials return the same body the open deployment returns
  * `/api/health` answers either way, so the compose healthcheck survives
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

USER = "operator"
PASSWORD = "correct-horse-battery-staple"

HEALTH_ROUTE = "/api/health"
GATED_ROUTE = "/api/health/llm"


def _clear_caches() -> None:
    """Settings and the engine are process-cached; the gate lives in Settings."""
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def _isolate_settings(database_url: str) -> Iterator[None]:
    """Leave no credentialed Settings behind for the rest of the suite."""
    _clear_caches()
    yield
    _clear_caches()


@pytest.fixture
def open_app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The app as it runs today: the gate configured with nothing."""
    monkeypatch.setenv("BASIC_AUTH_USER", "")
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "")
    _clear_caches()
    return create_app()


@pytest.fixture
def gated_app(monkeypatch: pytest.MonkeyPatch) -> FastAPI:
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


async def test_open_app_serves_api_anonymously(open_app: FastAPI) -> None:
    async with _client(open_app) as client:
        response = await client.get(GATED_ROUTE)

    assert response.status_code == 200


async def test_open_app_serves_health_anonymously(open_app: FastAPI) -> None:
    async with _client(open_app) as client:
        response = await client.get(HEALTH_ROUTE)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_gated_app_rejects_an_anonymous_api_call(gated_app: FastAPI) -> None:
    async with _client(gated_app) as client:
        response = await client.get(GATED_ROUTE)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")


async def test_gated_app_rejects_a_wrong_password(gated_app: FastAPI) -> None:
    async with _client(gated_app) as client:
        response = await client.get(GATED_ROUTE, auth=(USER, "not-the-password"))

    assert response.status_code == 401


async def test_gated_app_keeps_health_open(gated_app: FastAPI) -> None:
    """The compose healthcheck and any uptime probe carry no credentials."""
    async with _client(gated_app) as client:
        response = await client.get(HEALTH_ROUTE)

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_credentials_reach_the_handler_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """An authenticated response is the open deployment's response.

    Both apps are built in turn rather than side by side: `Settings` is cached
    per process, so two apps alive at once would answer from one credential set.
    """
    monkeypatch.setenv("BASIC_AUTH_USER", USER)
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", PASSWORD)
    _clear_caches()
    async with _client(create_app()) as client:
        gated = await client.get(GATED_ROUTE, auth=(USER, PASSWORD))

    monkeypatch.setenv("BASIC_AUTH_USER", "")
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "")
    _clear_caches()
    async with _client(create_app()) as client:
        opened = await client.get(GATED_ROUTE)

    assert gated.status_code == 200
    assert opened.status_code == 200
    assert gated.json() == opened.json()
