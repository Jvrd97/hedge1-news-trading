# [review:need-review] auth-01
# summary: hang the HTTP Basic gate on the application itself, so it covers
# every /api route including the ones added later.
"""FastAPI application factory and ASGI entrypoint.

The image runs this module via `uvicorn src.web.main:app` (see Dockerfile).
The application mounts:
- `/api/*` — backend routers (health for slice #1, dashboard later)
- `/` — static frontend `dist/` build, when present

`verify_basic_auth` is an application-level dependency: it runs ahead of every
API route, so a router added later is gated without being wired up for it. The
static mount is a Starlette `Mount`, which dependencies do not reach — the
bundle it serves is public code, while everything it talks to is not (ADR-0030).
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from src.dashboard.router import router as dashboard_router
from src.health.router import router as health_router
from src.prices.api import router as prices_router
from src.reports.api import router as reports_router
from src.settings.api import router as settings_router
from src.shared.auth import verify_basic_auth
from src.shared.clients.capital_com.api import router as epics_router
from src.shared.http_logging import HttpAccessLogMiddleware
from src.shared.logging import configure_logging

FRONTEND_DIST_ENV = "FRONTEND_DIST_DIR"
DEFAULT_FRONTEND_DIST = "/app/frontend_dist"


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(
        title="hedge1",
        version="0.1.0",
        dependencies=[Depends(verify_basic_auth)],
    )
    app.add_middleware(HttpAccessLogMiddleware)
    app.include_router(health_router, prefix="/api")
    app.include_router(dashboard_router, prefix="/api")
    app.include_router(prices_router, prefix="/api")
    app.include_router(reports_router, prefix="/api")
    app.include_router(epics_router, prefix="/api")
    app.include_router(settings_router, prefix="/api")

    dist_dir = Path(os.getenv(FRONTEND_DIST_ENV, DEFAULT_FRONTEND_DIST))
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    return app


app = create_app()
