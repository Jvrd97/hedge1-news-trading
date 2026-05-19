from __future__ import annotations

from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.news.models import News


class NewsArticle(Protocol):
    url_hash: str
    url: str
    title: str
    snippet: str
    source: str
    published_at: datetime


def _article_to_row(article: NewsArticle) -> dict[str, object]:
    return {
        "url_hash": article.url_hash,
        "url": article.url,
        "title": article.title,
        "snippet": article.snippet,
        "source": article.source,
        "published_at": article.published_at,
        "fetched_at": datetime.now(UTC),
    }


async def upsert_news_batch(session: AsyncSession, articles: list[NewsArticle]) -> int:
    """Insert articles; skip duplicates by url_hash. Returns count of inserted rows."""
    if not articles:
        return 0
    rows = [_article_to_row(a) for a in articles]
    stmt = pg_insert(News).values(rows).on_conflict_do_nothing(index_elements=["url_hash"])
    result = await session.execute(stmt)
    rc: int = result.rowcount  # type: ignore[attr-defined]  # DML returns CursorResult at runtime
    return rc


async def list_recent(session: AsyncSession, limit: int = 50) -> list[News]:
    """Return the most recent news rows ordered by published_at DESC."""
    stmt = select(News).order_by(News.published_at.desc()).limit(limit)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def fetch_news_in_window(
    session: AsyncSession,
    start_ts: datetime,
    end_ts: datetime,
    limit: int,
) -> list[News]:
    """Return news with `published_at` in `[start_ts, end_ts)` newest-first.

    End-exclusive so adjacent orchestrator-tick windows tile without gaps or
    overlap: `current_run.started_at` is simultaneously the end of the prior
    window and the start of the next one (consilium-01).
    """
    stmt = (
        select(News)
        .where(News.published_at >= start_ts, News.published_at < end_ts)
        .order_by(News.published_at.desc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_by_ids(session: AsyncSession, news_ids: list[int]) -> list[News]:
    """Hydrate news rows by id, ordered by published_at ASC.

    Caller is the dashboard chain-detail endpoint — wants chronological order
    so the rendered side panel reads top-down as the LLM saw it.
    """
    if not news_ids:
        return []
    stmt = select(News).where(News.id.in_(news_ids)).order_by(News.published_at.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())

async def update_checkbox(session: AsyncSession, news_id: int, checked: bool) -> None:
    stmt = select(News).where(News.id == news_id).with_for_update()
    result = await session.execute(stmt)
    news_item = result.scalar_one_or_none()
    if news_item is None:
        raise ValueError(f"News item with id '{news_id}' not found")
    news_item.checked = checked
    await session.commit()
