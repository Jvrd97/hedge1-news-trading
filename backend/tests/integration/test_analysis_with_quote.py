"""Integration: score_and_analyze(news, quote) emits absolute TP/SL prices (ADR-0023).

Boundary: testcontainers Postgres + respx-mocked Ollama/OpenAI. Quote is synthetic —
no real CapitalClient needed (analysis never imports the broker client).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest_asyncio
import respx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.shared.dto.quote import Quote

CASSETTES = Path(__file__).parents[1] / ".cassettes"
QWEN_RELEVANT = json.loads((CASSETTES / "ollama_qwen_relevant.json").read_text())
OPENAI_WITH_QUOTE = json.loads(
    (CASSETTES / "analysis_openai_with_quote.json").read_text()
)

OLLAMA_URL = "http://localhost:11434"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"

_QUOTE = Quote(
    bid=Decimal("1.0800"),
    ask=Decimal("1.0802"),
    fetched_at=datetime(2026, 5, 14, 11, 0, tzinfo=UTC),
)


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM signals"))
        await conn.execute(text("DELETE FROM llm_calls"))
        await conn.execute(text("DELETE FROM news"))


async def _insert_news(engine: AsyncEngine) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, :title, '', 'reuters', now(), now()) RETURNING id"
            ),
            {
                "h": "c" * 64,
                "url": "https://example.com/dovish-fed",
                "title": "Fed minutes read dovish",
            },
        )
        return int(result.scalar_one())


def _make_svc(
    session: AsyncSession, http: httpx.AsyncClient
) -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        session=session,
        http=http,
        ollama_url=OLLAMA_URL,
        qwen_model="qwen2.5:3b-instruct",
        qwen_threshold=0.6,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key="test-key",
    )


@respx.mock
async def test_score_and_analyze_emits_absolute_prices_from_quote(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    news_id = await _insert_news(test_engine)
    respx.post(f"{OLLAMA_URL}/api/generate").mock(
        return_value=httpx.Response(200, json=QWEN_RELEVANT)
    )
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=OPENAI_WITH_QUOTE)
    )

    async with AsyncSession(test_engine) as session, httpx.AsyncClient() as http:
        news = await session.get(News, news_id)
        assert news is not None
        result = await _make_svc(session, http).score_and_analyze(news, _QUOTE)

    assert result is not None
    assert result.entry_price_estimate == 1.0802
    assert result.take_profit_price == 1.0964
    assert result.stop_loss_price == 1.0694
    # quote_fetched_at is stamped post-parse from the quote, not emitted by the LLM.
    assert result.quote_fetched_at == _QUOTE.fetched_at
