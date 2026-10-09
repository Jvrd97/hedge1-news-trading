# [review:need-review] news-themes
# summary: adds CRUD over news_themes next to the news queries.
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.news.models import News, NewsTheme
from src.news.themes import (
    ThemeNotFoundError,
    normalize_direction_hint,
    normalize_epics,
    normalize_name,
    normalize_search_terms,
)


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


@dataclass(frozen=True, slots=True)
class ThemeFields:
    """Every editable column of a theme. Updates replace the whole row, so a
    nullable `direction_hint` never has to tell "unset" from "clear"."""

    name: str
    description: str
    search_terms: str
    epics: tuple[str, ...]
    direction_hint: str | None
    enabled: bool


def _apply(theme: NewsTheme, fields: ThemeFields) -> None:
    theme.name = normalize_name(fields.name)
    theme.description = fields.description.strip()
    theme.search_terms = normalize_search_terms(fields.search_terms)
    theme.epics = normalize_epics(fields.epics)
    theme.direction_hint = normalize_direction_hint(fields.direction_hint)
    theme.enabled = fields.enabled


async def list_themes(session: AsyncSession, *, enabled_only: bool = False) -> list[NewsTheme]:
    """Themes ordered by id (creation order), optionally only the enabled ones."""
    stmt = select(NewsTheme).order_by(NewsTheme.id)
    if enabled_only:
        stmt = stmt.where(NewsTheme.enabled.is_(True))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def create_theme(session: AsyncSession, fields: ThemeFields) -> NewsTheme:
    """Insert one theme. A duplicate name surfaces as IntegrityError."""
    theme = NewsTheme()
    _apply(theme, fields)
    session.add(theme)
    await session.commit()
    await session.refresh(theme)
    return theme


async def update_theme(
    session: AsyncSession, theme_id: int, fields: ThemeFields
) -> NewsTheme:
    """Replace every editable field of one theme."""
    theme = await session.get(NewsTheme, theme_id, with_for_update=True)
    if theme is None:
        raise ThemeNotFoundError(f"theme {theme_id} not found")
    _apply(theme, fields)
    await session.commit()
    await session.refresh(theme)
    return theme


async def delete_theme(session: AsyncSession, theme_id: int) -> None:
    theme = await session.get(NewsTheme, theme_id)
    if theme is None:
        raise ThemeNotFoundError(f"theme {theme_id} not found")
    await session.delete(theme)
    await session.commit()
