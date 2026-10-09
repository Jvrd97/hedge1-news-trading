# [review:need-review] news-themes
# summary: adds theme CRUD (functions + /api/news/themes router) and the
# enabled-theme read the tick uses for prompts.
"""Public API for the `news` module (ADR-0003).

Other modules import only from here — never from news.models, news.repo,
news.services, or news.adapters directly.
"""

from __future__ import annotations

from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.news.adapters.current_api import (
    CurrentApiClient,
    CurrentApiNotConfiguredError,
    verify_api_key,
)
from src.news.models import THEME_NAME_MAX_LENGTH, News, NewsTheme
from src.news.repo import (
    ThemeFields,
    create_theme,
    delete_theme,
    fetch_news_in_window,
    list_by_ids,
    list_recent,
    list_themes,
    update_theme,
)
from src.news.themes import InvalidThemeError, ThemeNotFoundError
from src.settings.credentials import resolved_settings
from src.shared.db.session import get_session

__all__ = [
    "CurrentApiNotConfiguredError",
    "InvalidThemeError",
    "News",
    "NewsTheme",
    "ThemeDTO",
    "ThemeFields",
    "ThemeInput",
    "ThemeNotFoundError",
    "create_news_theme",
    "delete_news_theme",
    "fetch_and_store_capi",
    "fetch_news_in_window",
    "list_enabled_themes",
    "list_news_by_ids",
    "list_news_themes",
    "list_recent_news",
    "router",
    "update_news_theme",
    "verify_currents_key",
]

# Re-exported under a name that says which provider it checks, since the
# settings module dispatches over several of these side by side.
verify_currents_key = verify_api_key


async def fetch_and_store_capi(session: AsyncSession) -> list[News]:
    """Phase 0: pull oil + gold news from Currents in parallel, scrape
    article bodies in parallel, bulk-INSERT once, return recent rows.

    One shared `httpx.AsyncClient` covers both the API queries and the
    article scrapes — no per-call client churn. The merged batch goes
    through a single `save_to_db`, so the wave-1 stage downstream sees
    everything as already-persisted rows.
    """
    capi_client = CurrentApiClient(settings=await resolved_settings(session))
    async with httpx.AsyncClient() as http:
        merged = await capi_client.fetch_all(http)
        await capi_client.save_to_db(merged, http=http)
    return await list_recent(session, limit=50)


async def list_recent_news(session: AsyncSession, limit: int = 50) -> list[News]:
    """Read recent news rows (ADR-0003 cross-module boundary)."""
    return await list_recent(session, limit)


async def list_news_by_ids(session: AsyncSession, news_ids: list[int]) -> list[News]:
    """Hydrate news rows by id, chronologically ascending.

    Used by the dashboard chart decision-chain endpoint to render the news
    the LLM saw without crossing into `news.repo` directly (ADR-0003).
    """
    return await list_by_ids(session, news_ids)


# ── themes ─────────────────────────────────────────────────────────────────


async def list_news_themes(session: AsyncSession) -> list[NewsTheme]:
    """Every theme, enabled or not, in creation order (admin UI)."""
    return await list_themes(session)


async def list_enabled_themes(session: AsyncSession) -> list[NewsTheme]:
    """Themes the tick searches for and shows to the stage-1 prompts."""
    return await list_themes(session, enabled_only=True)


async def create_news_theme(session: AsyncSession, fields: ThemeFields) -> NewsTheme:
    return await create_theme(session, fields)


async def update_news_theme(
    session: AsyncSession, theme_id: int, fields: ThemeFields
) -> NewsTheme:
    return await update_theme(session, theme_id, fields)


async def delete_news_theme(session: AsyncSession, theme_id: int) -> None:
    await delete_theme(session, theme_id)



class ThemeInput(BaseModel):
    """Full theme body for create and replace."""

    name: str = Field(min_length=1, max_length=THEME_NAME_MAX_LENGTH)
    description: str = ""
    search_terms: str = ""
    epics: list[str] = Field(default_factory=list)
    direction_hint: Literal["BUY", "SELL"] | None = None
    enabled: bool = True

    def to_fields(self) -> ThemeFields:
        return ThemeFields(
            name=self.name,
            description=self.description,
            search_terms=self.search_terms,
            epics=tuple(self.epics),
            direction_hint=self.direction_hint,
            enabled=self.enabled,
        )


class ThemeDTO(BaseModel):
    id: int
    name: str
    description: str
    search_terms: str
    epics: list[str]
    direction_hint: str | None
    enabled: bool

    @classmethod
    def from_row(cls, row: NewsTheme) -> ThemeDTO:
        return cls(
            id=row.id,
            name=row.name,
            description=row.description,
            search_terms=row.search_terms,
            epics=list(row.epics),
            direction_hint=row.direction_hint,
            enabled=row.enabled,
        )


class ThemeDeleted(BaseModel):
    id: int


router = APIRouter(tags=["news"], prefix="/news/themes")

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _duplicate_name(exc: IntegrityError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"A theme with this name already exists ({type(exc.orig).__name__}).",
    )


@router.get("", response_model=list[ThemeDTO])
async def get_themes(session: SessionDep) -> list[ThemeDTO]:
    return [ThemeDTO.from_row(t) for t in await list_news_themes(session)]


@router.post("", response_model=ThemeDTO, status_code=status.HTTP_201_CREATED)
async def post_theme(body: ThemeInput, session: SessionDep) -> ThemeDTO:
    try:
        theme = await create_news_theme(session, body.to_fields())
    except InvalidThemeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except IntegrityError as exc:
        await session.rollback()
        raise _duplicate_name(exc) from exc
    return ThemeDTO.from_row(theme)


@router.put("/{theme_id}", response_model=ThemeDTO)
async def put_theme(theme_id: int, body: ThemeInput, session: SessionDep) -> ThemeDTO:
    try:
        theme = await update_news_theme(session, theme_id, body.to_fields())
    except ThemeNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except InvalidThemeError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except IntegrityError as exc:
        await session.rollback()
        raise _duplicate_name(exc) from exc
    return ThemeDTO.from_row(theme)


@router.delete("/{theme_id}", response_model=ThemeDeleted)
async def remove_theme(theme_id: int, session: SessionDep) -> ThemeDeleted:
    try:
        await delete_news_theme(session, theme_id)
    except ThemeNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return ThemeDeleted(id=theme_id)
