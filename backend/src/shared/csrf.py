# [review:need-review] security-hardening
# summary: CSRF guard — mutating /api requests need the X-Requested-With marker
# or a same-origin Origin header; GETs and non-API paths pass untouched.
"""CSRF guard for the API.

HTTP Basic credentials are cached by the browser and attached to every request
to the origin, including a form POST that a foreign page submits. Several
mutating endpoints take no body (run the pipeline, sync the account), so a
JSON content type is no defence either. A mutating request under `/api`
therefore has to show one of:

* `X-Requested-With: hedge1` — a custom header. A cross-site page can only set
  it through `fetch`, which triggers a CORS preflight this app never approves.
* an `Origin` whose host equals the request's `Host` — a same-origin browser
  call that did not set the marker.

Requests with neither (curl, a cross-site form) get 403. Pure ASGI rather than
`BaseHTTPMiddleware`, so streaming responses are not buffered.
"""

from __future__ import annotations

import json
from typing import Final
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

CSRF_HEADER: Final[str] = "X-Requested-With"
CSRF_HEADER_VALUE: Final[str] = "hedge1"

_API_PREFIX: Final[str] = "/api"
_MUTATING_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_FORBIDDEN_STATUS: Final[int] = 403
_FORBIDDEN_DETAIL: Final[str] = (
    f"Cross-site request refused: send the header '{CSRF_HEADER}: {CSRF_HEADER_VALUE}'."
)


def _is_api_path(path: str) -> bool:
    return path == _API_PREFIX or path.startswith(_API_PREFIX + "/")


def _same_origin(headers: Headers) -> bool:
    """True when `Origin` names the very host the request was sent to."""
    origin = headers.get("origin")
    host = headers.get("host")
    if not origin or not host or origin == "null":
        return False
    return urlsplit(origin).netloc.lower() == host.lower()


def is_allowed(method: str, path: str, headers: Headers) -> bool:
    """Whether a request may reach the app. Safe methods always may."""
    if method.upper() not in _MUTATING_METHODS or not _is_api_path(path):
        return True
    if headers.get(CSRF_HEADER) == CSRF_HEADER_VALUE:
        return True
    return _same_origin(headers)


class CsrfGuardMiddleware:
    """Reject mutating `/api` requests that cannot prove a same-site origin."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or is_allowed(
            scope["method"], scope["path"], Headers(scope=scope)
        ):
            await self._app(scope, receive, send)
            return
        body = json.dumps({"detail": _FORBIDDEN_DETAIL}).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": _FORBIDDEN_STATUS,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
