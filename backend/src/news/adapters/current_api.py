from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select

from src.news.models import News
from src.news.parser import NewsParser
from src.shared.config import get_settings
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)


class CurrentApiNotConfiguredError(RuntimeError):
    """Raised when Currents API access is requested without an API key."""


class CurrentApiClient:
    def __init__(self, limit: int = 50) -> None:
        self.settings = get_settings()
        api_key = self.settings.current_api_key
        if not api_key:
            raise CurrentApiNotConfiguredError("Currents API key is not configured.")
        self.headers: dict[str, str] = {"Authorization": api_key}
        self.limit = limit

    async def get_news_oil(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                "https://api.currentsapi.services/v1/search",
                params={
                    "keywords": "oil, american wars, oil price, oil market",
                    "language": "en",
                    "page_size": self.limit,
                },
                headers=self.headers,
            )
            response.raise_for_status()

        news_items: list[dict[str, Any]] = response.json().get("news", [])
        logger.info("currents_api fetched %d oil articles", len(news_items))
        return news_items

    async def get_news_gold(self) -> list[dict[str, Any]]:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.get(
                "https://api.currentsapi.services/v1/search",
                params={
                    "keywords": "gold or XAU, price of gold, gold price, gold market",
                    "language": "en",
                    "page_size": self.limit,
                },
                headers=self.headers,
            )
            response.raise_for_status()

        news_items: list[dict[str, Any]] = response.json().get("news", [])
        logger.info("currents_api fetched %d gold articles", len(news_items))
        return news_items

    async def save_to_db(self, news_items: list[dict[str, Any]]) -> None:
        session_factory = get_sessionmaker()
        async with session_factory() as session:
            for item in news_items:
                title = item.get("title") or ""
                description = item.get("description") or ""
                published = item.get("published")
                url = item.get("url") or ""
                source = item.get("source") or item.get("author") or ""
                parser = NewsParser()
                datax = await parser.fetch(url)

                if not published or not url:
                    logger.info("Skipping item with missing required fields: %s", title)
                    continue

                uuid_from_elementsx = self.create_uuid_for_news(
                    title=title, published=published, url=url
                )

                existing = await session.execute(
                    select(News).where(News.uuid_from_elements == uuid_from_elementsx)
                )
                if existing.scalar_one_or_none() is not None:
                    logger.info("Duplicate news item found, skipping: %s", title)
                    continue

                news_entry = News(
                    uuid_from_elements=uuid_from_elementsx,
                    url_hash=hashlib.sha256(url.encode("utf-8")).hexdigest(),
                    url=url,
                    title=title,
                    snippet=description,
                    full_text=datax if datax else None,
                    source=source,
                    published_at=self.parse_published_datetime(published),
                    fetched_at=datetime.now(UTC),
                )
                session.add(news_entry)

            await session.commit()

    @staticmethod
    def create_uuid_for_news(*, title: str, published: str, url: str) -> str:
        payload = f"{title}|{published}|{url}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def parse_published_datetime(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def main() -> None:
    client = CurrentApiClient(limit=10)
    news_items = await client.get_news_gold()
    news_items2 = await client.get_news_oil()

    if news_items:
        await client.save_to_db(news_items)
    if news_items2:
        await client.save_to_db(news_items2)


if __name__ == "__main__":
    asyncio.run(main())
