# [review:need-review] integ-tests-misc
# summary: integration — seeded themes, CRUD over /api/news/themes (client
# sends the CSRF marker), and the enabled-only read the tick uses.
"""Integration: the `news_themes` table and the endpoints over it."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from src.news.api import list_enabled_themes
from src.shared.config import get_settings
from src.shared.csrf import CSRF_HEADER, CSRF_HEADER_VALUE
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

SEEDED_THEME_COUNT = 5
TEST_THEME = "Test theme: shipping rates"


@pytest_asyncio.fixture
async def client(database_url: str) -> AsyncIterator[AsyncClient]:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={CSRF_HEADER: CSRF_HEADER_VALUE},
    ) as http:
        yield http


@pytest_asyncio.fixture(autouse=True)
async def drop_test_themes(db_session: AsyncSession) -> AsyncIterator[None]:
    """The suite shares one database: leave only the seeded rows behind."""
    yield
    await db_session.execute(
        text("DELETE FROM news_themes WHERE name = :name"), {"name": TEST_THEME}
    )
    await db_session.commit()


async def test_migration_seeds_the_starter_themes(db_session: AsyncSession) -> None:
    themes = await list_enabled_themes(db_session)

    assert len(themes) == SEEDED_THEME_COUNT
    ai = next(t for t in themes if t.name == "AI disrupts proprietary software")
    assert "ADBE" in ai.epics
    assert ai.direction_hint == "SELL"


async def test_theme_crud_round_trip(client: AsyncClient, db_session: AsyncSession) -> None:
    created = await client.post(
        "/api/news/themes",
        json={
            "name": TEST_THEME,
            "description": "Container freight spikes.",
            "search_terms": "container freight rates,  Red Sea shipping, container freight rates",
            "epics": ["zim", "MAERSK", "zim"],
            "direction_hint": "BUY",
            "enabled": False,
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["search_terms"] == "container freight rates, Red Sea shipping"
    assert body["epics"] == ["ZIM", "MAERSK"]
    theme_id = body["id"]

    # Disabled themes are listed for the admin but not handed to the tick.
    listed = (await client.get("/api/news/themes")).json()
    assert any(t["id"] == theme_id for t in listed)
    assert all(t.name != TEST_THEME for t in await list_enabled_themes(db_session))

    replaced = await client.put(
        f"/api/news/themes/{theme_id}",
        json={**body, "direction_hint": None, "enabled": True},
    )
    assert replaced.status_code == 200
    assert replaced.json()["direction_hint"] is None
    assert replaced.json()["enabled"] is True

    duplicate = await client.post("/api/news/themes", json={"name": TEST_THEME})
    assert duplicate.status_code == 409

    deleted = await client.delete(f"/api/news/themes/{theme_id}")
    assert deleted.status_code == 200
    assert (await client.delete(f"/api/news/themes/{theme_id}")).status_code == 404


async def test_unknown_direction_is_rejected(client: AsyncClient) -> None:
    response = await client.post(
        "/api/news/themes", json={"name": TEST_THEME, "direction_hint": "HOLD"}
    )

    assert response.status_code == 422
