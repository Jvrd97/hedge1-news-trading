# [review:need-review] run11-09-filter-impact-score
# summary: the borderline aggregation is now asserted against llm_calls.impact
"""Integration: list_calls_by_period window/pagination + period_stats aggregation.

Boundary: testcontainers Postgres, no HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis import repo
from src.analysis.models import LLMCall
from src.analysis.repo import BORDERLINE_DELTA
from src.analysis.schemas import Period

_THRESHOLD = 0.6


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
            {"h": "a" * 64, "url": "https://example.com/n", "title": "Fed news"},
        )
        return int(result.scalar_one())


async def _add_call(
    session: AsyncSession,
    *,
    news_id: int,
    model: str,
    decision: str,
    created_at: datetime,
    qwen_confidence: Decimal | None = None,
    impact: Decimal | None = None,
) -> None:
    session.add(
        LLMCall(
            news_id=news_id,
            model=model,
            decision=decision,
            cost_usd=Decimal("0"),
            created_at=created_at,
            qwen_confidence=qwen_confidence,
            impact=impact,
        )
    )


async def test_list_calls_by_period_window_filters_by_age(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    now = datetime.now(UTC)
    async with AsyncSession(test_engine) as session:
        await _add_call(
            session, news_id=news_id, model="gpt-4o", decision="signal",
            created_at=now - timedelta(hours=1),
        )
        await _add_call(
            session, news_id=news_id, model="gpt-4o", decision="signal",
            created_at=now - timedelta(days=2),
        )
        await _add_call(
            session, news_id=news_id, model="gpt-4o", decision="signal",
            created_at=now - timedelta(days=10),
        )
        await _add_call(
            session, news_id=news_id, model="gpt-4o", decision="signal",
            created_at=now - timedelta(days=40),
        )
        await session.commit()

        assert len(await repo.list_calls_by_period(session, Period.DAY)) == 1
        assert len(await repo.list_calls_by_period(session, Period.WEEK)) == 2
        assert len(await repo.list_calls_by_period(session, Period.MONTH)) == 3
        assert len(await repo.list_calls_by_period(session, Period.ALL)) == 4


async def test_list_calls_by_period_newest_first_with_pagination(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    now = datetime.now(UTC)
    async with AsyncSession(test_engine) as session:
        for i in range(5):
            await _add_call(
                session, news_id=news_id, model="gpt-4o", decision=f"d{i}",
                created_at=now - timedelta(minutes=i),
            )
        await session.commit()

        page1 = await repo.list_calls_by_period(session, Period.ALL, limit=2, offset=0)
        page2 = await repo.list_calls_by_period(session, Period.ALL, limit=2, offset=2)

    assert [c.decision for c in page1] == ["d0", "d1"]
    assert [c.decision for c in page2] == ["d2", "d3"]


async def test_period_stats_decision_counts(test_engine: AsyncEngine) -> None:
    news_id = await _insert_news(test_engine)
    now = datetime.now(UTC)
    async with AsyncSession(test_engine) as session:
        await _add_call(session, news_id=news_id, model="q", decision="relevant", created_at=now)
        await _add_call(session, news_id=news_id, model="q", decision="relevant", created_at=now)
        await _add_call(session, news_id=news_id, model="q", decision="irrelevant", created_at=now)
        await _add_call(session, news_id=news_id, model="gpt-4o", decision="signal", created_at=now)
        await session.commit()

        stats = await repo.period_stats(session, Period.DAY, threshold=_THRESHOLD)

    assert stats.total_calls == 4
    assert stats.decision_counts == {"relevant": 2, "irrelevant": 1, "signal": 1}


async def test_period_stats_qwen_confidence_min_avg_max(
    test_engine: AsyncEngine,
) -> None:
    news_id = await _insert_news(test_engine)
    now = datetime.now(UTC)
    async with AsyncSession(test_engine) as session:
        for conf in ("0.5000", "0.5800", "0.6200", "0.7000"):
            await _add_call(
                session, news_id=news_id, model="q", decision="irrelevant",
                created_at=now, qwen_confidence=Decimal(conf),
            )
        # a GPT row with no qwen_confidence must not affect the aggregates
        await _add_call(session, news_id=news_id, model="gpt-4o", decision="signal", created_at=now)
        await session.commit()

        stats = await repo.period_stats(session, Period.DAY, threshold=_THRESHOLD)

    assert stats.qwen_confidence_min == 0.5
    assert stats.qwen_confidence_max == 0.7
    assert stats.qwen_confidence_avg == 0.6


async def test_period_stats_borderline_count_within_delta_of_threshold(
    test_engine: AsyncEngine,
) -> None:
    """Borderline = `impact` within ±BORDERLINE_DELTA of the threshold.

    The gate moved from confidence to impact in run11-09, so the metric counts
    the calls a threshold nudge would actually flip. A row with a borderline
    confidence but a far-from-threshold impact must not be counted.
    """
    news_id = await _insert_news(test_engine)
    now = datetime.now(UTC)
    assert BORDERLINE_DELTA == 0.05
    async with AsyncSession(test_engine) as session:
        # threshold 0.6 -> borderline window [0.55, 0.65]
        for impact in ("0.5000", "0.5800", "0.6200", "0.7000"):
            await _add_call(
                session, news_id=news_id, model="q", decision="irrelevant",
                created_at=now, impact=Decimal(impact),
            )
        # borderline confidence, zero impact — the old metric counted this one
        await _add_call(
            session, news_id=news_id, model="q", decision="irrelevant",
            created_at=now, qwen_confidence=Decimal("0.6000"),
            impact=Decimal("0.0500"),
        )
        await _add_call(session, news_id=news_id, model="gpt-4o", decision="signal", created_at=now)
        await session.commit()

        stats = await repo.period_stats(session, Period.DAY, threshold=_THRESHOLD)

    assert stats.borderline_count == 2  # impact 0.58 and 0.62


async def test_period_stats_empty_window(test_engine: AsyncEngine) -> None:
    async with AsyncSession(test_engine) as session:
        stats = await repo.period_stats(session, Period.DAY, threshold=_THRESHOLD)

    assert stats.total_calls == 0
    assert stats.decision_counts == {}
    assert stats.qwen_confidence_min is None
    assert stats.qwen_confidence_avg is None
    assert stats.qwen_confidence_max is None
    assert stats.borderline_count == 0
