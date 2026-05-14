"""Integration: news ingestion pipeline + GET /api/news.

Boundary: testcontainers Postgres + respx-mocked GDELT + ASGITransport FastAPI.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.news.models import News
from src.orchestrator.services import run_hourly_chain
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

CASSETTE = json.loads(
    (Path(__file__).parents[1] / ".cassettes" / "gdelt_spy_response.json").read_text()
)
GDELT_BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
CASSETTE_ARTICLE_COUNT = len(CASSETTE["articles"])


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_news(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    """Wipe news and FK-dependent analysis tables before and after each test."""
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))


@respx.mock
async def test_run_hourly_chain_inserts_news(test_engine: AsyncEngine) -> None:
    respx.get(GDELT_BASE_URL).mock(return_value=httpx.Response(200, json=CASSETTE))

    await run_hourly_chain(engine=test_engine)

    async with AsyncSession(test_engine) as session:
        result = await session.execute(select(News))
        rows = result.scalars().all()

    assert len(rows) == CASSETTE_ARTICLE_COUNT
    assert all(len(r.url_hash) == 64 for r in rows)


@respx.mock
async def test_run_hourly_chain_idempotent_no_duplicates(test_engine: AsyncEngine) -> None:
    respx.get(GDELT_BASE_URL).mock(return_value=httpx.Response(200, json=CASSETTE))

    await run_hourly_chain(engine=test_engine)
    await run_hourly_chain(engine=test_engine)

    async with AsyncSession(test_engine) as session:
        result = await session.execute(select(News))
        rows = result.scalars().all()

    assert len(rows) == CASSETTE_ARTICLE_COUNT


async def test_get_news_endpoint_returns_dto_list(database_url: str) -> None:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/news?limit=10")

    assert response.status_code == 200
    data = response.json()
    assert isinstance(data, list)


@respx.mock
async def test_get_news_endpoint_returns_inserted_rows(
    database_url: str, test_engine: AsyncEngine
) -> None:
    respx.get(GDELT_BASE_URL).mock(return_value=httpx.Response(200, json=CASSETTE))
    await run_hourly_chain(engine=test_engine)

    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/news?limit=50")

    assert response.status_code == 200
    data = response.json()
    assert len(data) == CASSETTE_ARTICLE_COUNT
    item = data[0]
    assert "id" in item
    assert "title" in item
    assert "source" in item
    assert "published_at" in item
    assert "fetched_at" in item
