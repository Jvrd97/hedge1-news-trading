"""Integration: list_unprocessed_signals filters processed_at IS NULL;
mark_signal_processed stamps the timestamp.

Boundary: testcontainers Postgres. No HTTP.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import httpx
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis import repo
from src.analysis.schemas import Direction, TradeSignal
from src.analysis.services import AnalysisServiceImpl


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
            {"h": "d" * 64, "url": "https://example.com/n", "title": "macro news"},
        )
        return int(result.scalar_one())


def _signal() -> TradeSignal:
    return TradeSignal(
        asset="US500",
        direction=Direction.BUY,
        confidence=0.7,
        entry_offset_pct=0.2,
        take_profit_pct=1.5,
        stop_loss_pct=1.0,
        entry_price_estimate=5441.0,
        take_profit_price=5500.0,
        stop_loss_price=5400.0,
        reasoning="test signal",
    )


def _make_svc(engine: AsyncEngine) -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        sessionmaker=async_sessionmaker(
            bind=engine, expire_on_commit=False, autoflush=False
        ),
        http=httpx.AsyncClient(),
        ollama_url="http://localhost:11434",
        qwen_model="qwen2.5:3b-instruct",
        qwen_threshold=0.6,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key="test-key",
        classifier_assets=("US500", "GOLD", "OIL_CRUDE"),
    )


async def test_list_unprocessed_excludes_processed_and_mark_stamps(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    news_id = await _insert_news(test_engine)
    async with AsyncSession(test_engine) as session:
        await repo.insert_signal(session, news_id=news_id, signal=_signal())
        await repo.insert_signal(session, news_id=news_id, signal=_signal())
        await session.commit()

    async with AsyncSession(test_engine) as session:
        svc = _make_svc(test_engine)
        unprocessed = await svc.list_unprocessed_signals(session)
        assert len(unprocessed) == 2
        assert all(s.processed_at is None for s in unprocessed)

        await svc.mark_signal_processed(session, unprocessed[0].id)

    async with AsyncSession(test_engine) as session:
        svc = _make_svc(test_engine)
        remaining = await svc.list_unprocessed_signals(session)

    assert len(remaining) == 1
    assert remaining[0].id == unprocessed[1].id

    # The marked signal now carries a processed_at timestamp.
    async with AsyncSession(test_engine) as session:
        row = (
            await session.execute(
                text("SELECT processed_at FROM signals WHERE id = :id"),
                {"id": unprocessed[0].id},
            )
        ).scalar_one()
    assert isinstance(row, datetime)
