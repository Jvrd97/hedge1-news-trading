# [review:need-review] security-hardening
# summary: unit — broker exception text is logged server-side, never echoed to the client.
"""Unit: a Capital.com failure answers 502 with a generic message.

Broker exceptions carry response bodies and request details; the client gets
a fixed sentence and the operator finds the specifics in the log.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from src.dashboard import router as dashboard_module
from src.settings.credentials import get_resolved_settings
from src.shared.clients.capital_com import CapitalAuthError, CapitalTransportError
from src.shared.config import Settings
from src.shared.db.session import get_session

BAD_GATEWAY = 502
SECRET_TEXT = "identifier=owner@example.com body={'errorCode':'error.invalid.details'}"


class _ExplodingClient:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def __aenter__(self) -> Any:
        raise self._exc

    async def __aexit__(self, *_: object) -> None:
        return None


async def _no_session() -> AsyncIterator[None]:
    yield None


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(dashboard_module.router, prefix="/api")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app.dependency_overrides[get_resolved_settings] = lambda: settings
    app.dependency_overrides[get_session] = _no_session
    return app


@pytest.mark.parametrize("exc_type", [CapitalAuthError, CapitalTransportError])
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/account/sync"),
        (
            "GET",
            "/api/dashboard/chart/candles"
            "?asset=US500&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z",
        ),
    ],
)
async def test_broker_error_text_is_not_echoed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    exc_type: type[Exception],
    method: str,
    path: str,
) -> None:
    monkeypatch.setattr(
        dashboard_module.CapitalClient,
        "create",
        lambda _settings: _ExplodingClient(exc_type(SECRET_TEXT)),
    )
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test") as client:
        response = await client.request(method, path)

    assert response.status_code == BAD_GATEWAY
    assert SECRET_TEXT not in response.text
    assert any(SECRET_TEXT in record.getMessage() for record in caplog.records)
