# [review:need-review] security-hardening
# summary: unit — the CSRF guard rejects cross-site mutating /api requests and
# lets the SPA (marker header / same-origin) and every GET through.
"""Unit: `src/shared/csrf.py` — mutating API calls must prove they come from the app.

A browser attaches Basic credentials to a cross-site form POST on its own, so
the gate alone does not stop CSRF on body-less endpoints. The guard demands
either the `X-Requested-With: hedge1` marker (a custom header a cross-site form
cannot set without a CORS preflight) or an `Origin` equal to the host.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from src.shared.csrf import CSRF_HEADER, CSRF_HEADER_VALUE, CsrfGuardMiddleware

MUTATING_METHODS = ("POST", "PUT", "PATCH", "DELETE")
API_ROUTE = "/api/thing"
NON_API_ROUTE = "/static-thing"
FORBIDDEN = 403
OK = 200


def _app() -> FastAPI:
    app = FastAPI()

    @app.api_route(API_ROUTE, methods=["GET", *MUTATING_METHODS])
    async def thing() -> dict[str, str]:
        return {"ok": "yes"}

    @app.post(NON_API_ROUTE)
    async def non_api() -> dict[str, str]:
        return {"ok": "yes"}

    app.add_middleware(CsrfGuardMiddleware)
    return app


def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=_app()), base_url="http://test")


@pytest.mark.parametrize("method", MUTATING_METHODS)
async def test_mutating_api_call_without_marker_is_rejected(method: str) -> None:
    async with _client() as client:
        response = await client.request(method, API_ROUTE)
    assert response.status_code == FORBIDDEN
    assert CSRF_HEADER in response.json()["detail"]


@pytest.mark.parametrize("method", MUTATING_METHODS)
async def test_mutating_api_call_with_marker_passes(method: str) -> None:
    async with _client() as client:
        response = await client.request(
            method, API_ROUTE, headers={CSRF_HEADER: CSRF_HEADER_VALUE}
        )
    assert response.status_code == OK


async def test_wrong_marker_value_is_rejected() -> None:
    async with _client() as client:
        response = await client.post(API_ROUTE, headers={CSRF_HEADER: "XMLHttpRequest"})
    assert response.status_code == FORBIDDEN


async def test_same_origin_post_passes_without_marker() -> None:
    async with _client() as client:
        response = await client.post(API_ROUTE, headers={"Origin": "http://test"})
    assert response.status_code == OK


async def test_cross_origin_post_is_rejected() -> None:
    async with _client() as client:
        response = await client.post(API_ROUTE, headers={"Origin": "https://evil.example"})
    assert response.status_code == FORBIDDEN


async def test_null_origin_is_rejected() -> None:
    async with _client() as client:
        response = await client.post(API_ROUTE, headers={"Origin": "null"})
    assert response.status_code == FORBIDDEN


async def test_get_is_never_checked() -> None:
    async with _client() as client:
        response = await client.get(API_ROUTE, headers={"Origin": "https://evil.example"})
    assert response.status_code == OK


async def test_non_api_path_is_not_checked() -> None:
    async with _client() as client:
        response = await client.post(NON_API_ROUTE)
    assert response.status_code == OK
