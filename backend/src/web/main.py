# [review:need-review] security-hardening news-themes
# summary: app factory — Basic gate app-wide, CSRF guard on mutating /api calls, startup
# checks for unreadable credentials and a switched-off auth gate; mounts /api/chat.
#          mounts the news-themes router next to the other admin routers.
"""FastAPI application factory and ASGI entrypoint.

The image runs this module via `uvicorn src.web.main:app` (see Dockerfile).
The application mounts:
- `/api/*` — backend routers (health for slice #1, dashboard later)
- `/` — static frontend `dist/` build, when present

`verify_basic_auth` is an application-level dependency: it runs ahead of every
API route, so a router added later is gated without being wired up for it. The
static mount is a Starlette `Mount`, which dependencies do not reach — the
bundle it serves is public code, while everything it talks to is not (ADR-0030).

`CsrfGuardMiddleware` refuses a mutating `/api` call that carries neither the
`X-Requested-With: hedge1` marker nor a same-origin `Origin`: the browser
replays cached Basic credentials on a cross-site form POST by itself.

The lifespan runs one check before the first request: can the stored
credentials be decrypted? A row full of ciphertext and no `CREDENTIALS_MASTER_KEY`
would otherwise degrade quietly to the `.env` values, and the operator would be
looking at a settings page reporting keys that nothing is using.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles

from src.chat.api import router as chat_router
from src.dashboard.router import router as dashboard_router
from src.health.router import router as health_router
from src.news.api import router as news_themes_router
from src.prices.api import router as prices_router
from src.reports.api import router as reports_router
from src.settings.api import router as settings_router
from src.settings.credentials import check_readable
from src.shared.auth import require_auth_for_live, verify_basic_auth, warn_if_auth_disabled
from src.shared.clients.capital_com.api import router as epics_router
from src.shared.config import get_settings
from src.shared.csrf import CsrfGuardMiddleware
from src.shared.http_logging import HttpAccessLogMiddleware
from src.shared.logging import configure_logging

FRONTEND_DIST_ENV = "FRONTEND_DIST_DIR"
DEFAULT_FRONTEND_DIST = "/app/frontend_dist"


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Refuse to serve on credentials this process cannot read, or live unauthenticated."""
    require_auth_for_live(get_settings())
    warn_if_auth_disabled(get_settings())
    await check_readable()
    yield


def create_app() -> FastAPI:
    configure_logging()
    app = FastAPI(
        title="hedge1",
        version="0.1.0",
        dependencies=[Depends(verify_basic_auth)],
        lifespan=_lifespan,
    )
    # The last middleware added is the outermost: the access log wraps the
    # CSRF guard, so a refused request still leaves a log line.
    app.add_middleware(CsrfGuardMiddleware)
    app.add_middleware(HttpAccessLogMiddleware)
    app.include_router(health_router, prefix="/api")
    app.include_router(dashboard_router, prefix="/api")
    app.include_router(prices_router, prefix="/api")
    app.include_router(reports_router, prefix="/api")
    app.include_router(epics_router, prefix="/api")
    app.include_router(settings_router, prefix="/api")
    app.include_router(chat_router, prefix="/api")
    app.include_router(news_themes_router, prefix="/api")

    dist_dir = Path(os.getenv(FRONTEND_DIST_ENV, DEFAULT_FRONTEND_DIST))
    if dist_dir.is_dir():
        app.mount("/", StaticFiles(directory=dist_dir, html=True), name="frontend")
    return app


app = create_app()
