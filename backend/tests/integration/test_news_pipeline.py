# [review:need-review] security-hardening news-themes
# summary: ASGI test clients send the CSRF marker header; the single-429 retry test
# expects one backoff, not the whole budget.
"""Integration: news ingestion pipeline + GET /api/news.

Boundary: testcontainers Postgres + respx-mocked Currents API + ASGITransport
FastAPI. The article full-text scraper (`NewsParser.fetch`) is stubbed so the
test never reaches out to the article URLs.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.news.adapters.current_api import (
    _RATE_LIMIT_BACKOFF_S,
    _RATE_LIMIT_RETRIES,
    CurrentApiClient,
)
from src.news.models import News
from src.news.parser import NewsParser
from src.orchestrator.services import run_hourly_chain
from src.shared.config import Settings, get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

CASSETTE = json.loads(
    (Path(__file__).parents[1] / ".cassettes" / "currents_api_response.json").read_text()
)
CURRENTS_SEARCH_URL = "https://api.currentsapi.services/v1/search"
CASSETTE_ARTICLE_COUNT = len(CASSETTE["news"])


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture(autouse=True)
def configured_currents_api(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Pin Settings for this module: Currents API needs a key (CurrentApiClient
    refuses to init without one), and Capital.com creds must be absent so the
    pipeline skips phases 2 & 3 — this test exercises news ingestion only.

    `.env` is disabled so only the env vars set here feed Settings, and the
    module-level settings/engine caches are rebuilt against the testcontainer
    DSN (`save_to_db` opens its own session via get_sessionmaker).
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.delenv("CAPITAL_COM_API_KEY", raising=False)
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    yield
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


@pytest.fixture(autouse=True)
def stub_article_scraper(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the full-text scraper so the pipeline never fetches article URLs."""

    async def _fake_fetch(
        self: NewsParser, http: object, url: str | None
    ) -> str | None:
        return f"stub full text for {url}"

    monkeypatch.setattr(NewsParser, "fetch", _fake_fetch)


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
    respx.get(CURRENTS_SEARCH_URL).mock(return_value=httpx.Response(200, json=CASSETTE))

    await run_hourly_chain(engine=test_engine)

    async with AsyncSession(test_engine) as session:
        rows = (await session.execute(select(News))).scalars().all()

    assert len(rows) == CASSETTE_ARTICLE_COUNT
    assert all(len(r.url_hash) == 64 for r in rows)
    assert all(len(r.uuid_from_elements) == 64 for r in rows)
    assert all(r.full_text and r.full_text.startswith("stub full text") for r in rows)


@respx.mock
async def test_run_hourly_chain_idempotent_no_duplicates(test_engine: AsyncEngine) -> None:
    respx.get(CURRENTS_SEARCH_URL).mock(return_value=httpx.Response(200, json=CASSETTE))

    await run_hourly_chain(engine=test_engine)
    await run_hourly_chain(engine=test_engine)

    async with AsyncSession(test_engine) as session:
        rows = (await session.execute(select(News))).scalars().all()

    assert len(rows) == CASSETTE_ARTICLE_COUNT


@respx.mock
async def test_currents_fetch_single_retries_once_on_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = CurrentApiClient(limit=10)
    route = respx.get(CURRENTS_SEARCH_URL).mock(
        side_effect=[
            httpx.Response(429, json={"status": "error"}),
            httpx.Response(200, json=CASSETTE),
        ]
    )
    delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr("src.news.adapters.current_api.asyncio.sleep", _fake_sleep)

    async with AsyncClient() as http:
        items = await client._fetch_single(http, "Bitcoin", "BTCUSD")

    assert len(items) == CASSETTE_ARTICLE_COUNT
    # Derived from the constants, not hard-coded: one 429 costs one retry and
    # one backoff, whatever the retry budget is (the per-tick RequestBudget
    # is what bounds the quota those retries spend).
    assert route.call_count == min(2, _RATE_LIMIT_RETRIES + 1)
    assert delays == list(_RATE_LIMIT_BACKOFF_S[: min(1, _RATE_LIMIT_RETRIES)])


@respx.mock
async def test_currents_fetch_single_raises_after_retry_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = CurrentApiClient(limit=10)
    route = respx.get(CURRENTS_SEARCH_URL).mock(
        return_value=httpx.Response(429, json={"status": "error"})
    )
    delays: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr("src.news.adapters.current_api.asyncio.sleep", _fake_sleep)

    async with AsyncClient() as http:
        with pytest.raises(httpx.HTTPStatusError):
            await client._fetch_single(http, "Bitcoin", "BTCUSD")

    assert route.call_count == _RATE_LIMIT_RETRIES + 1
    assert delays == list(_RATE_LIMIT_BACKOFF_S[:_RATE_LIMIT_RETRIES])


async def test_save_to_db_handles_within_batch_url_duplicates(
    test_engine: AsyncEngine,
) -> None:
    """Two items with same URL but different titles must not raise IntegrityError.

    Reproduces the prod UniqueViolationError on uq_news_url_hash: uuid dedupe
    (title|published|url) passes but url_hash collides on commit.
    """
    client = CurrentApiClient(limit=10)
    items = [
        {
            "title": "Oil prices climb on supply concerns",
            "description": "desc A",
            "url": "https://example.com/markets/oil-prices-climb",
            "author": "Desk A",
            "published": "2026-03-24 11:10:00 +0000",
        },
        {
            "title": "Oil prices climb on supply concerns — The Korea Times",
            "description": "desc B (syndicated)",
            "url": "https://example.com/markets/oil-prices-climb",
            "author": "Desk B",
            "published": "2026-03-24 12:00:00 +0000",
        },
    ]

    await client.save_to_db(items)

    async with AsyncSession(test_engine) as session:
        rows = (await session.execute(select(News))).scalars().all()
    assert len(rows) == 1


async def test_save_to_db_concurrent_calls_idempotent(test_engine: AsyncEngine) -> None:
    """Two concurrent save_to_db calls with same items race on commit; ON CONFLICT
    DO NOTHING must produce exactly one row, not raise IntegrityError."""
    client = CurrentApiClient(limit=10)
    items = [
        {
            "title": "Gold holds near record",
            "description": "desc",
            "url": "https://example.com/markets/gold-holds-record",
            "author": "Markets",
            "published": "2026-03-24 09:45:00 +0000",
        }
    ]

    await asyncio.gather(client.save_to_db(items), client.save_to_db(items))

    async with AsyncSession(test_engine) as session:
        rows = (await session.execute(select(News))).scalars().all()
    assert len(rows) == 1


async def test_get_news_endpoint_returns_dto_list(database_url: str) -> None:
    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
        response = await client.get("/api/news?limit=10")

    assert response.status_code == 200
    assert isinstance(response.json(), list)


@respx.mock
async def test_get_news_endpoint_returns_inserted_rows(
    database_url: str, test_engine: AsyncEngine
) -> None:
    respx.get(CURRENTS_SEARCH_URL).mock(return_value=httpx.Response(200, json=CASSETTE))
    await run_hourly_chain(engine=test_engine)

    app = create_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    ) as client:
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
