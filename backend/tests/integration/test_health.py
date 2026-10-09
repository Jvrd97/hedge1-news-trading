# [review:need-review] security-hardening
# summary: ASGI test clients send the CSRF marker header the web app now requires.
"""End-to-end smoke: Alembic migration + GET /api/health.

Boundary: HTTP via ASGITransport + real Postgres (testcontainers).
Asserts:
  - `_meta` table exists and contains the seed row (proves migration ran)
  - `/api/health` returns `{"status":"ok","db":"1"}` (proves FastAPI → DB plumbing)
"""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app


async def test_meta_table_seeded(db_session: AsyncSession) -> None:
    result = await db_session.execute(text("SELECT value FROM _meta WHERE key = 'schema_version'"))
    assert result.scalar_one() == "0001_initial"


async def test_health_endpoint_returns_ok(database_url: str) -> None:
    # `app = create_app()` runs at import time and caches Settings with the
    # process-default DSN. Clear all three caches so the testcontainer DSN
    # actually reaches asyncpg.
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "1"}
