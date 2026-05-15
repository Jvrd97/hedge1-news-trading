"""Integration: record_llm_call persists qwen_confidence + raw_response, round-trips.

Boundary: testcontainers Postgres, no HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis import repo
from src.analysis.models import LLMCall
from src.analysis.schemas import Period


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> AsyncIterator[None]:
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))


async def _insert_news(
    engine: AsyncEngine,
    *,
    url_hash: str = "a" * 64,
    url: str = "https://example.com/fed-news",
    title: str = "Fed raises rates",
) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, :title, '', 'reuters', now(), now()) RETURNING id"
            ),
            {"h": url_hash, "url": url, "title": title},
        )
        return int(result.scalar_one())


async def test_record_llm_call_persists_qwen_confidence_and_raw_response(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    async with AsyncSession(test_engine) as session:
        await repo.record_llm_call(
            session,
            news_id=news_id,
            model="qwen2.5:3b",
            decision="relevant",
            prompt_tokens=120,
            completion_tokens=15,
            qwen_confidence=Decimal("0.8500"),
            raw_response={"relevant": True, "confidence": 0.85},
        )
        await session.commit()
        row = (await session.execute(select(LLMCall))).scalar_one()

    assert row.qwen_confidence == Decimal("0.8500")
    assert row.raw_response == {"relevant": True, "confidence": 0.85}
    assert row.run_id is None


async def test_record_llm_call_defaults_new_fields_to_null(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    async with AsyncSession(test_engine) as session:
        await repo.record_llm_call(
            session, news_id=news_id, model="gpt-4o", decision="openai_error"
        )
        await session.commit()
        row = (await session.execute(select(LLMCall))).scalar_one()

    assert row.qwen_confidence is None
    assert row.raw_response is None
    assert row.run_id is None


async def test_list_calls_by_period_round_trips_capture_fields(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    raw = {"asset": "EURUSD", "direction": "BUY", "confidence": 0.82}
    async with AsyncSession(test_engine) as session:
        await repo.record_llm_call(
            session,
            news_id=news_id,
            model="gpt-4o",
            decision="signal",
            prompt_tokens=150,
            completion_tokens=50,
            cost_usd=Decimal("0.001500"),
            raw_response=raw,
        )
        await session.commit()
        rows = await repo.list_calls_by_period(session, Period.ALL)

    assert len(rows) == 1
    row = rows[0]
    assert row.news_id == news_id
    assert row.news_title == "Fed raises rates"
    assert row.news_url == "https://example.com/fed-news"
    assert row.model == "gpt-4o"
    assert row.decision == "signal"
    assert row.prompt_tokens == 150
    assert row.completion_tokens == 50
    assert row.cost_usd == Decimal("0.001500")
    assert row.raw_response == raw
    assert row.qwen_confidence is None
    assert row.run_id is None
