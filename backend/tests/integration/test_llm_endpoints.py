# [review:need-review] run11-09-filter-impact-score
# summary: seeded llm_calls carry impact so the stats borderline count is real
"""Integration: GET /api/llm/calls + GET /api/llm/stats.

Boundary: testcontainers Postgres + ASGITransport FastAPI client.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import LLMCall
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app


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


async def _insert_news(engine: AsyncEngine) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, :title, '', 'reuters', now(), now()) RETURNING id"
            ),
            {
                "h": "a" * 64,
                "url": "https://example.com/fed",
                "title": "Fed decision",
            },
        )
        return int(result.scalar_one())


async def _seed_calls(test_engine: AsyncEngine, news_id: int) -> None:
    now = datetime.now(UTC)
    async with AsyncSession(test_engine) as session:
        session.add(
            LLMCall(
                news_id=news_id, model="qwen2.5:3b", decision="relevant",
                prompt_tokens=120, completion_tokens=15, cost_usd=Decimal("0"),
                qwen_confidence=Decimal("0.6200"), impact=Decimal("0.4200"),
                raw_response={"relevant": True, "confidence": 0.62},
                created_at=now - timedelta(minutes=1),
            )
        )
        session.add(
            LLMCall(
                news_id=news_id, model="qwen2.5:3b", decision="irrelevant",
                cost_usd=Decimal("0"), qwen_confidence=Decimal("0.3000"),
                impact=Decimal("0.1000"),
                raw_response={"relevant": False, "confidence": 0.30},
                created_at=now - timedelta(minutes=2),
            )
        )
        session.add(
            LLMCall(
                news_id=news_id, model="gpt-4o", decision="signal",
                prompt_tokens=150, completion_tokens=50, cost_usd=Decimal("0.001500"),
                raw_response={"asset": "EURUSD", "direction": "BUY", "confidence": 0.82},
                created_at=now - timedelta(minutes=3),
            )
        )
        await session.commit()


def _client() -> AsyncClient:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    app = create_app()
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    )


async def test_get_llm_calls_pagination_newest_first(test_engine: AsyncEngine) -> None:
    news_id = await _insert_news(test_engine)
    await _seed_calls(test_engine, news_id)

    async with _client() as client:
        page1 = await client.get("/api/llm/calls?period=all&limit=2&offset=0")
        page2 = await client.get("/api/llm/calls?period=all&limit=2&offset=2")

    assert page1.status_code == 200
    assert page2.status_code == 200
    body1 = page1.json()
    body2 = page2.json()
    assert [c["decision"] for c in body1] == ["relevant", "irrelevant"]
    assert [c["decision"] for c in body2] == ["signal"]
    assert body1[0]["news_title"] == "Fed decision"
    assert body1[0]["news_url"] == "https://example.com/fed"


async def test_get_llm_calls_carries_capture_fields(test_engine: AsyncEngine) -> None:
    news_id = await _insert_news(test_engine)
    await _seed_calls(test_engine, news_id)

    async with _client() as client:
        resp = await client.get("/api/llm/calls?period=all&limit=100")

    rows = {c["decision"]: c for c in resp.json()}
    qwen = rows["relevant"]
    assert qwen["qwen_confidence"] == "0.6200"
    assert qwen["raw_response"] == {"relevant": True, "confidence": 0.62}
    assert qwen["prompt_tokens"] == 120
    gpt = rows["signal"]
    assert gpt["qwen_confidence"] is None
    assert gpt["raw_response"] == {
        "asset": "EURUSD", "direction": "BUY", "confidence": 0.82
    }
    assert gpt["cost_usd"] == "0.001500"


async def test_get_llm_calls_invalid_period_returns_400(
    test_engine: AsyncEngine,
) -> None:
    async with _client() as client:
        resp = await client.get("/api/llm/calls?period=bogus")
    assert resp.status_code == 400


async def test_get_llm_stats_shape(test_engine: AsyncEngine) -> None:
    news_id = await _insert_news(test_engine)
    await _seed_calls(test_engine, news_id)

    async with _client() as client:
        resp = await client.get("/api/llm/stats?period=all")

    assert resp.status_code == 200
    body = resp.json()
    assert body["total_calls"] == 3
    assert body["decision_counts"] == {"relevant": 1, "irrelevant": 1, "signal": 1}
    assert body["qwen_confidence_min"] == 0.3
    assert body["qwen_confidence_max"] == 0.62
    # Counted on `impact`, not confidence (run11-09): threshold 0.4, delta
    # 0.05 -> window [0.35, 0.45]; only the impact-0.42 row qualifies.
    assert body["borderline_count"] == 1


async def test_get_llm_stats_invalid_period_returns_400(
    test_engine: AsyncEngine,
) -> None:
    async with _client() as client:
        resp = await client.get("/api/llm/stats?period=bogus")
    assert resp.status_code == 400
