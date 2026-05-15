"""Integration: filter_unanalyzed_news_ids — the cross-module composition entry
point that lets the orchestrator find news still lacking an LLM call.

"Analyzed" = the news row has >=1 `llm_calls` row. The query lives in `analysis`
because `llm_calls` is `analysis`'s table (ADR-0003); the orchestrator hands in
news ids and gets back the unanalyzed subset.

Boundary: testcontainers Postgres. No HTTP.
"""

from __future__ import annotations

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.api import filter_unanalyzed_news_ids


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))


async def _insert_news(engine: AsyncEngine, marker: str) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet, source,"
                "  published_at, fetched_at)"
                " VALUES (:u, :h, :url, :title, '', 'reuters', now(), now())"
                " RETURNING id"
            ),
            {
                "u": f"uuid-{marker}",
                "h": marker.ljust(64, "0"),
                "url": f"https://example.com/{marker}",
                "title": f"news {marker}",
            },
        )
        return int(result.scalar_one())


async def _insert_llm_call(engine: AsyncEngine, news_id: int) -> None:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO llm_calls (news_id, model, decision, cost_usd, created_at)"
                " VALUES (:nid, 'qwen', 'relevant', 0, now())"
            ),
            {"nid": news_id},
        )


async def test_returns_only_news_without_an_llm_call(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    analyzed = await _insert_news(test_engine, "a")
    fresh_one = await _insert_news(test_engine, "b")
    fresh_two = await _insert_news(test_engine, "c")
    await _insert_llm_call(test_engine, analyzed)

    async with AsyncSession(test_engine) as session:
        unanalyzed = await filter_unanalyzed_news_ids(
            session, [analyzed, fresh_one, fresh_two]
        )

    assert unanalyzed == {fresh_one, fresh_two}


async def test_empty_input_returns_empty_set(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    async with AsyncSession(test_engine) as session:
        assert await filter_unanalyzed_news_ids(session, []) == set()


async def test_all_analyzed_returns_empty_set(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    news_id = await _insert_news(test_engine, "a")
    await _insert_llm_call(test_engine, news_id)
    # A second llm_call on the same news must not change the verdict.
    await _insert_llm_call(test_engine, news_id)

    async with AsyncSession(test_engine) as session:
        assert await filter_unanalyzed_news_ids(session, [news_id]) == set()
