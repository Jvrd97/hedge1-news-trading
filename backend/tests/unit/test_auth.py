# [review:need-review] auth-01
# summary: unit — the Basic Auth gate: disabled by empty credentials, 401 with a
# challenge when they are set, the health whitelist, and require_auth_enabled.
"""Unit: `src/shared/auth.py` — the app-level HTTP Basic gate.

Boundary: a throwaway FastAPI app wired exactly like `web/main.py` (the gate as
an app-level dependency) behind an ASGITransport client. No database, no real
routers — the gate is settings plus request headers and nothing else.

What these lock down:
  * empty credentials leave every route reachable (tailnet mode, `make dev`)
  * configured credentials turn an anonymous request into 401 + WWW-Authenticate
  * a wrong user and a wrong password are both rejected
  * `/api/health` answers either way, `/api/health/llm` does not
  * `require_auth_enabled` refuses to serve while the gate is off
  * the password reaches neither the log stream nor the response body
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from src.shared.auth import PUBLIC_PATHS, require_auth_enabled, verify_basic_auth
from src.shared.config import Settings, get_settings

USER = "operator"
PASSWORD = "correct-horse-battery-staple"

OPEN_ROUTE = "/api/dashboard/state"
HEALTH_ROUTE = "/api/health"
NESTED_HEALTH_ROUTE = "/api/health/llm"
GATED_ROUTE = "/api/settings/keys"


def _settings(*, user: str | None, password: str | None) -> Settings:
    """Settings with only the gate fields pinned; everything else stays default."""
    return Settings(
        basic_auth_user=user,
        basic_auth_password=SecretStr(password) if password is not None else None,
    )


def _app(settings: Settings) -> FastAPI:
    """The wiring `web/main.py` uses: one gate dependency for the whole app."""
    app = FastAPI(dependencies=[Depends(verify_basic_auth)])

    @app.get(OPEN_ROUTE)
    async def open_route() -> dict[str, str]:
        return {"route": "open"}

    @app.get(HEALTH_ROUTE)
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(NESTED_HEALTH_ROUTE)
    async def nested_health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(GATED_ROUTE, dependencies=[Depends(require_auth_enabled)])
    async def gated_route() -> dict[str, str]:
        return {"route": "gated"}

    app.dependency_overrides[get_settings] = lambda: settings
    return app


def _client(settings: Settings) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=_app(settings)), base_url="http://test")


@pytest.fixture
def enabled() -> Settings:
    return _settings(user=USER, password=PASSWORD)


@pytest.fixture
def disabled() -> Settings:
    return _settings(user=None, password=None)


async def test_gate_off_lets_an_anonymous_request_through(disabled: Settings) -> None:
    """Empty credentials keep today's behaviour: no header, no rejection."""
    async with _client(disabled) as client:
        response = await client.get(OPEN_ROUTE)

    assert response.status_code == 200
    assert response.json() == {"route": "open"}


async def test_gate_off_when_only_the_user_is_set() -> None:
    """Half a credential pair is not a credential — the gate stays open."""
    async with _client(_settings(user=USER, password=None)) as client:
        response = await client.get(OPEN_ROUTE)

    assert response.status_code == 200


async def test_gate_off_when_the_password_is_the_empty_string() -> None:
    """`BASIC_AUTH_PASSWORD=` in the env file reads as empty, not as a password."""
    async with _client(_settings(user=USER, password="")) as client:
        response = await client.get(OPEN_ROUTE)

    assert response.status_code == 200


async def test_missing_header_is_401_with_a_basic_challenge(enabled: Settings) -> None:
    """The challenge header is what makes Safari show its native login prompt."""
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE)

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")


async def test_wrong_password_is_401_with_a_basic_challenge(enabled: Settings) -> None:
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, auth=(USER, "not-the-password"))

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith("Basic")


async def test_wrong_user_is_401(enabled: Settings) -> None:
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, auth=("intruder", PASSWORD))

    assert response.status_code == 401


async def test_malformed_authorization_header_is_401(enabled: Settings) -> None:
    """Garbage in the header is a failed attempt, not a 500."""
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, headers={"Authorization": "Basic not-base64!!"})

    assert response.status_code == 401


async def test_bearer_token_is_401(enabled: Settings) -> None:
    """Only the Basic scheme counts; anything else is unauthenticated."""
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, headers={"Authorization": "Bearer whatever"})

    assert response.status_code == 401


async def test_correct_credentials_reach_the_handler(enabled: Settings) -> None:
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, auth=(USER, PASSWORD))

    assert response.status_code == 200
    assert response.json() == {"route": "open"}


async def test_health_answers_with_the_gate_on(enabled: Settings) -> None:
    """External monitors poll /api/health without credentials."""
    async with _client(enabled) as client:
        response = await client.get(HEALTH_ROUTE)

    assert response.status_code == 200


async def test_health_answers_with_the_gate_off(disabled: Settings) -> None:
    async with _client(disabled) as client:
        response = await client.get(HEALTH_ROUTE)

    assert response.status_code == 200


async def test_nested_health_path_stays_behind_the_gate(enabled: Settings) -> None:
    """The whitelist matches whole paths: /api/health/llm reports configuration."""
    assert NESTED_HEALTH_ROUTE not in PUBLIC_PATHS

    async with _client(enabled) as client:
        response = await client.get(NESTED_HEALTH_ROUTE)

    assert response.status_code == 401


async def test_require_auth_enabled_refuses_while_the_gate_is_off(disabled: Settings) -> None:
    """A route holding broker credentials must not serve an open deployment."""
    async with _client(disabled) as client:
        response = await client.post(GATED_ROUTE)

    assert response.status_code == 403
    assert "authentication" in response.json()["detail"].lower()


async def test_require_auth_enabled_serves_an_authenticated_request(enabled: Settings) -> None:
    async with _client(enabled) as client:
        response = await client.post(GATED_ROUTE, auth=(USER, PASSWORD))

    assert response.status_code == 200
    assert response.json() == {"route": "gated"}


async def test_require_auth_enabled_still_needs_the_credentials(enabled: Settings) -> None:
    """The extra dependency adds to the gate, it does not replace it."""
    async with _client(enabled) as client:
        response = await client.post(GATED_ROUTE)

    assert response.status_code == 401


async def test_comparison_goes_through_compare_digest(enabled: Settings) -> None:
    """`==` on a secret leaks its length and prefix through timing."""
    with patch(
        "src.shared.auth.secrets.compare_digest", wraps=secrets.compare_digest
    ) as compare_digest:
        async with _client(enabled) as client:
            response = await client.get(OPEN_ROUTE, auth=(USER, PASSWORD))

    assert response.status_code == 200
    assert compare_digest.call_count >= 2  # user and password, both in constant time


@pytest.fixture
def capture_all_logs() -> Iterator[logging.Handler]:
    """Attach a recording handler to the root logger at DEBUG for one test."""

    class _Recorder(logging.Handler):
        def __init__(self) -> None:
            super().__init__(level=logging.DEBUG)
            self.lines: list[str] = []

        def emit(self, record: logging.LogRecord) -> None:
            self.lines.append(self.format(record))

    recorder = _Recorder()
    root = logging.getLogger()
    previous_level = root.level
    root.addHandler(recorder)
    root.setLevel(logging.DEBUG)
    try:
        yield recorder
    finally:
        root.removeHandler(recorder)
        root.setLevel(previous_level)


@pytest.mark.parametrize("supplied", [PASSWORD, "not-the-password"])
async def test_password_never_reaches_the_logs_or_the_body(
    enabled: Settings, capture_all_logs: logging.Handler, supplied: str
) -> None:
    """Neither outcome may write the secret anywhere the operator can read it."""
    async with _client(enabled) as client:
        response = await client.get(OPEN_ROUTE, auth=(USER, supplied))

    lines = getattr(capture_all_logs, "lines", [])
    assert not any(PASSWORD in line for line in lines)
    assert PASSWORD not in response.text
