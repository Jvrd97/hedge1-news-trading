"""Integration: news.fetch_news_in_window — windowed news read for the
orchestrator's 6-hourly cadence (consilium-01).

`fetch_news_in_window(session, start_ts, end_ts, limit)` returns rows whose
`published_at` falls in `[start_ts, end_ts)` ordered by `published_at` DESC,
capped at `limit`. End-exclusive so adjacent run windows never overlap and
never gap (current_run.started_at == next_run window-start).

Boundary: testcontainers Postgres, no HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.news.api import fetch_news_in_window


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_news(test_engine: AsyncEngine) -> AsyncIterator[None]:
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM news"))
    yield
    async with test_engine.begin() as conn:
        await conn.execute(text("DELETE FROM news"))


async def _insert_news_at(
    engine: AsyncEngine, marker: str, published_at: datetime
) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet, source,"
                "  published_at, fetched_at)"
                " VALUES (:u, :h, :url, :title, '', 'reuters', :pa, now())"
                " RETURNING id"
            ),
            {
                "u": f"uuid-{marker}",
                "h": marker.ljust(64, "0"),
                "url": f"https://example.com/{marker}",
                "title": f"news {marker}",
                "pa": published_at,
            },
        )
        return int(result.scalar_one())


async def test_returns_only_rows_inside_window(test_engine: AsyncEngine) -> None:
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=6)
    before = await _insert_news_at(test_engine, "before", t0 - timedelta(minutes=1))
    inside = await _insert_news_at(test_engine, "inside", t0 + timedelta(hours=1))
    after = await _insert_news_at(test_engine, "after", t1 + timedelta(seconds=1))

    async with AsyncSession(test_engine) as session:
        rows = await fetch_news_in_window(session, t0, t1, limit=200)

    ids = {r.id for r in rows}
    assert ids == {inside}
    assert before not in ids
    assert after not in ids


async def test_window_is_end_exclusive_no_overlap_no_gap(
    test_engine: AsyncEngine,
) -> None:
    """The boundary timestamp belongs to the NEXT window, not the current one."""
    boundary = datetime(2026, 5, 14, 18, 0, 0, tzinfo=UTC)
    inserted = await _insert_news_at(test_engine, "boundary", boundary)

    prev_start = boundary - timedelta(hours=6)
    next_end = boundary + timedelta(hours=6)
    async with AsyncSession(test_engine) as session:
        prev_window = await fetch_news_in_window(session, prev_start, boundary, 200)
        next_window = await fetch_news_in_window(session, boundary, next_end, 200)

    prev_ids = {r.id for r in prev_window}
    next_ids = {r.id for r in next_window}
    assert inserted not in prev_ids, "boundary row must NOT be in prev window"
    assert inserted in next_ids, "boundary row MUST be in next window"


async def test_limit_truncates_keeping_newest(test_engine: AsyncEngine) -> None:
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=6)
    ids: list[int] = []
    for minute in range(5):
        ids.append(
            await _insert_news_at(
                test_engine, f"m{minute}", t0 + timedelta(minutes=minute)
            )
        )

    async with AsyncSession(test_engine) as session:
        rows = await fetch_news_in_window(session, t0, t1, limit=2)

    # Newest-first, so the two latest minutes survive.
    assert [r.id for r in rows] == [ids[4], ids[3]]


async def test_empty_window_returns_empty_list(test_engine: AsyncEngine) -> None:
    t0 = datetime(2026, 5, 14, 12, 0, 0, tzinfo=UTC)
    t1 = t0 + timedelta(hours=6)
    async with AsyncSession(test_engine) as session:
        rows = await fetch_news_in_window(session, t0, t1, limit=200)
    assert rows == []
