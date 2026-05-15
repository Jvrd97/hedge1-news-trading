"""Public API for the `news` module (ADR-0003).

Other modules import only from here — never from news.models, news.repo,
news.services, or news.adapters directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from src.news.adapters.current_api import CurrentApiClient, CurrentApiNotConfiguredError
from src.news.models import News
from src.news.repo import list_recent

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "CurrentApiNotConfiguredError",
    "News",
    "fetch_and_store_capi",
    "list_recent_news",
]


async def fetch_and_store_capi(session: AsyncSession) -> list[News]:
    """Pull oil + gold news from the Currents API, persist them, and return the
    recent rows. This is the `/news/fetch` entrypoint (ADR-0003 boundary)."""
    capi_client = CurrentApiClient(limit=50)
    news_items = await capi_client.get_news_oil()
    news_items2 = await capi_client.get_news_gold()
    await capi_client.save_to_db(news_items)
    await capi_client.save_to_db(news_items2)

    return await list_recent(session, limit=50)


async def list_recent_news(session: AsyncSession, limit: int = 50) -> list[News]:
    """Read recent news rows (ADR-0003 cross-module boundary)."""
    return await list_recent(session, limit)
