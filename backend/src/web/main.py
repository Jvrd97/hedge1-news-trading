# [review:need-review] selfreview-02
# summary: mount the reports router alongside the existing /api routers.
"""FastAPI application factory and ASGI entrypoint.

The image runs this module via `uvicorn src.web.main:app` (see Dockerfile).
The application mounts:
- `/api/*` — backend routers (health for slice #1, dashboard later)
- `/` — static frontend `dist/` build, when present
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from src.dashboard.router import router as dashboard_router
from src.health.router import router as health_router
from src.prices.api import router as prices_router
from src.reports.api import router as reports_router
from src.settings.api import router as settings_router
from src.shared.clients.capital_com.api import router as epics_router
from src.shared.http_logging import HttpAccessLogMiddleware
from src.shared.logging import configure_logging

FRONTEND_DIST_ENV = "FRONTEND_DIST_DIR"
DEFAULT_FRONTEND_DIST = "/app/frontend_dist"


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(title="hedge1", version="0.1.0")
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
