from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from src.news import repo
from src.news.adapters.gdelt import GdeltClient
from src.news.models import News

logger = logging.getLogger(__name__)


class NewsServiceImpl:
    def __init__(self, gdelt: GdeltClient, session: AsyncSession) -> None:
        self._gdelt = gdelt
        self._session = session

    async def fetch_recent(self) -> list[News]:
        articles = await self._gdelt.fetch_articles()
        inserted = await repo.upsert_news_batch(self._session, articles)
        await self._session.commit()
        logger.info(
            "news.fetch_recent completed",
            extra={"fetched": len(articles), "inserted": inserted},
        )
        return await repo.list_recent(self._session)
