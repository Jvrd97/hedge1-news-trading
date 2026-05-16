from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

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
        """Idempotent bulk insert via INSERT ... ON CONFLICT DO NOTHING.

        Dedup happens at three layers:
        1. In-Python: skip items with missing required fields, dedup the batch by url_hash.
        2. DB pre-query: filter out url_hashes already persisted, so we skip the
           expensive `parser.fetch(url)` call for known duplicates.
        3. ON CONFLICT DO NOTHING on commit: covers the race with a concurrent
           writer (e.g. another fetch endpoint running in parallel).
        """
        prepared: dict[str, dict[str, Any]] = {}
        for item in news_items:
            title = item.get("title") or ""
            published = item.get("published")
            url = item.get("url") or ""
            if not published or not url:
                logger.info("Skipping item with missing required fields: %s", title)
                continue

            url_hash = hashlib.sha256(url.encode("utf-8")).hexdigest()
            if url_hash in prepared:
                continue
            prepared[url_hash] = {
                "title": title,
                "description": item.get("description") or "",
                "published": published,
                "url": url,
                "source": item.get("source") or item.get("author") or "",
                "url_hash": url_hash,
                "uuid_from_elements": self.create_uuid_for_news(
                    title=title, published=published, url=url
                ),
            }

        if not prepared:
            return

        session_factory = get_sessionmaker()
        async with session_factory() as session:
            existing_hashes = set(
                (
                    await session.execute(
                        select(News.url_hash).where(News.url_hash.in_(prepared.keys()))
                    )
                ).scalars()
            )
            to_insert = [p for h, p in prepared.items() if h not in existing_hashes]
            if not to_insert:
                return

            parser = NewsParser()
            rows: list[dict[str, Any]] = []
            now = datetime.now(UTC)
            for p in to_insert:
                full_text = await parser.fetch(p["url"])
                rows.append(
                    {
                        "uuid_from_elements": p["uuid_from_elements"],
                        "url_hash": p["url_hash"],
                        "url": p["url"],
                        "title": p["title"],
                        "snippet": p["description"],
                        "full_text": full_text if full_text else None,
                        "source": p["source"],
                        "published_at": self.parse_published_datetime(p["published"]),
                        "fetched_at": now,
                    }
                )

            await session.execute(pg_insert(News).on_conflict_do_nothing(), rows)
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
