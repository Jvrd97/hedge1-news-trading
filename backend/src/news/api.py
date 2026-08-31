# [review:need-review] apikeys-01
# summary: Phase 0 takes the Currents key from resolved settings, and the
# module exposes the key check the settings page's verify button calls.
"""Public API for the `news` module (ADR-0003).

Other modules import only from here — never from news.models, news.repo,
news.services, or news.adapters directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import httpx

from src.news.adapters.current_api import (
    CurrentApiClient,
    CurrentApiNotConfiguredError,
    verify_api_key,
)
from src.news.models import News
from src.news.repo import fetch_news_in_window, list_by_ids, list_recent
from src.settings.credentials import resolved_settings

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "CurrentApiNotConfiguredError",
    "News",
    "fetch_and_store_capi",
    "fetch_news_in_window",
    "list_news_by_ids",
    "list_recent_news",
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
