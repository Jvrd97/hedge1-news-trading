"""Per-request HTTP logging middleware.

Emits one structured log line per request with method, path, status, duration_ms,
and a generated request_id. Skips noisy endpoints (`/api/health*`) by default
to keep dashboard polling out of the log.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

logger = logging.getLogger("http.access")

_QUIET_PATHS: tuple[str, ...] = ("/api/health", "/api/logs")


class HttpAccessLogMiddleware(BaseHTTPMiddleware):
    """Log one JSON line per HTTP request."""

    def __init__(self, app: ASGIApp, *, quiet_paths: tuple[str, ...] = _QUIET_PATHS) -> None:
        super().__init__(app)
        self._quiet_paths = quiet_paths

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = uuid.uuid4().hex[:12]
        request.state.request_id = request_id
        start = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.exception(
                "http_request_failed",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "duration_ms": duration_ms,
                },
            )
            raise

        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["x-request-id"] = request_id

        if request.url.path.startswith(self._quiet_paths) and response.status_code < 400:
            return response

        log_fn = logger.warning if response.status_code >= 400 else logger.info
        log_fn(
            "http_request",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response
