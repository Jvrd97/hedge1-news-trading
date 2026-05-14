"""Public API for the `news` module (ADR-0003).

Other modules import only from here — never from news.models, news.repo,
news.services, or news.adapters directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Protocol

import httpx

from src.news.adapters.gdelt import GdeltClient
from src.news.models import News
from src.news.repo import list_recent
from src.news.services import NewsServiceImpl

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class NewsService(Protocol):
    async def fetch_recent(self) -> list[News]: ...


@asynccontextmanager
async def news_service_cm(session: AsyncSession, query: str) -> AsyncIterator[NewsService]:
    """Context manager that wires up and tears down a NewsService."""
    async with httpx.AsyncClient() as http:
        yield NewsServiceImpl(GdeltClient(http, query), session)


async def list_recent_news(session: AsyncSession, limit: int = 50) -> list[News]:
    """Read recent news rows (ADR-0003 cross-module boundary)."""
    return await list_recent(session, limit)
