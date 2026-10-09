# [review:need-review] apikeys-01
# summary: the "no key configured" case now cuts at `resolved_settings`, the
# seam the endpoint actually resolves its Currents key through.
"""Integration: POST /api/news/fetch uses Currents API boundary, not deleted GDELT settings."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
import src.dashboard.router as dashboard_router
import src.news.api as news_api_module
from httpx import ASGITransport, AsyncClient
from src.news.models import News
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app


@pytest.mark.asyncio
async def test_fetch_news_endpoint_does_not_depend_on_gdelt_settings(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_fetch_and_store_capi(session: object) -> list[News]:
        del session
        now = datetime.now(UTC)
        return [
            News(
                id=1,
                uuid_from_elements="u1",
                url_hash="h1",
                url="https://example.com/1",
                title="Oil news",
                snippet="snippet 1",
                source="tests",
                published_at=now,
                fetched_at=now,
                full_text=None,
            ),
            News(
                id=2,
                uuid_from_elements="u2",
                url_hash="h2",
                url="https://example.com/2",
                title="Gold news",
                snippet="snippet 2",
                source="tests",
                published_at=now,
                fetched_at=now,
                full_text=None,
            ),
        ]

    monkeypatch.delattr("src.shared.config.Settings.gdelt_query", raising=False)
    monkeypatch.setattr(dashboard_router, "fetch_and_store_capi", _fake_fetch_and_store_capi)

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
        response = await client.post("/api/news/fetch")

    assert response.status_code == 200
    assert response.json() == {"fetched": 2, "total_recent": 2}


@pytest.mark.asyncio
async def test_fetch_news_endpoint_returns_503_without_current_api_key(
    database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The endpoint resolves the key through `resolved_settings` (stored value
    # else env), so that is the seam an "unset everywhere" test has to cut at —
    # patching the adapter's own `get_settings` no longer sits on the path.
    async def _no_currents_key(session: object) -> Settings:
        del session
        return get_settings().model_copy(update={"current_api_key": None})

    monkeypatch.setattr(news_api_module, "resolved_settings", _no_currents_key)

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
        response = await client.post("/api/news/fetch")

    assert response.status_code == 503
    assert response.json() == {"detail": "Currents API key is not configured."}
