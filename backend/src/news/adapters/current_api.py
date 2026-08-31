# [review:need-review] apikeys-01
# summary: the Currents key arrives as resolved Settings instead of straight
# from env, and a cheap key check backs the settings page's verify button
from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.news.concurrency import api_semaphore
from src.news.models import News
from src.news.parser import NewsParser
from src.news.url_key import hash_url
from src.shared.clients.capital_com.repo import get_tradeable_epics
from src.shared.config import Settings, get_settings, reveal
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://api.currentsapi.services/v1/search"
# Currents rejects anything larger with 400 INVALID_QUERY on the Free tier.
_FREE_TIER_MAX_PAGE_SIZE = 20
_RATE_LIMIT_RETRIES = 0
_RATE_LIMIT_BACKOFF_S = (1.0, 2.0)

# Key check (settings page). Short timeout — the operator is waiting on it.
_VERIFY_TIMEOUT_S = 10.0
# Statuses that mean "read the key and refused it", as opposed to an outage.
_KEY_REJECTION_STATUSES = frozenset({401, 403})


def _publisher_of(item: dict[str, Any]) -> str:
    """Publisher for one Currents article: its domain, author as a last resort.

    `News.source` feeds the consilium pack, where "Reuters" and "a personal
    blog" must not read alike. Currents returns no publisher field, so the URL
    host is the only honest answer.
    """
    url = str(item.get("url") or "")
    host = urlsplit(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host or str(item.get("source") or item.get("author") or "")


def _strip_nul(s: str) -> str:
    """Postgres TEXT rejects 0x00 bytes — scraped HTML occasionally contains
    them (broken pages, embedded binary). Strip silently on the way in.
    """
    return s.replace("\x00", "")


class CurrentApiNotConfiguredError(RuntimeError):
    """Raised when Currents API access is requested without an API key."""


class CurrentApiClient:
    """Currents-API client + bulk persister.

    Phase 0 parallelisation: `fetch_and_store_all` runs both keyword
    queries in parallel under `api_semaphore`, deduplicates by url_hash,
    scrapes article bodies via `asyncio.gather` under `scrape_semaphore`,
    then writes one bulk INSERT ... ON CONFLICT DO NOTHING. Callers pass
    in a shared `httpx.AsyncClient` so we don't create a new client per
    request.
    """

    def __init__(
        self,
        limit: int = _FREE_TIER_MAX_PAGE_SIZE,
        settings: Settings | None = None,
    ) -> None:
        # `settings` is how the resolved credential arrives: `news/api.py` passes
        # the Settings that already carries the stored key. Falling back to the
        # env-only `get_settings()` keeps the standalone `python -m` entry point
        # working without a database.
        self.settings = settings if settings is not None else get_settings()
        api_key = reveal(self.settings.current_api_key)
        if not api_key:
            raise CurrentApiNotConfiguredError("Currents API key is not configured.")
        self.headers: dict[str, str] = {"Authorization": api_key}
        self.limit = limit

    async def _fetch_single(
        self, http: httpx.AsyncClient, keyword: str, label: str
    ) -> list[dict[str, Any]]:
        last_response: httpx.Response | None = None
        for attempt in range(_RATE_LIMIT_RETRIES + 1):
            async with api_semaphore():
                response = await http.get(
                    _SEARCH_URL,
                    params={
                        "keywords": keyword,
                        "language": "en",
                        "page_size": self.limit,
                    },
                    headers=self.headers,
                    timeout=30.0,
                )
            if response.status_code == 429:
                logger.warning(
                    "currents_api 429 for %s kw=%r body=%r",
                    label, keyword, response.text[:200],
                )
            if response.status_code != 429:
                if response.is_error:
                    # Currents API explains 4xx in the body ("invalid apikey",
                    # quota exhausted, bad param); raise_for_status drops it.
                    logger.error(
                        "currents_api HTTP %d for %s kw=%r body=%r",
                        response.status_code, label, keyword, response.text[:500],
                    )
                response.raise_for_status()
                payload = response.json()
                # A 200 carrying {"status": "error"} would otherwise surface as
                # a quiet "fetched 0 articles" and look like a slow news hour.
                if payload.get("status") not in (None, "ok"):
                    logger.warning(
                        "currents_api %s kw=%r: HTTP 200 with status=%r msg=%r",
                        label, keyword, payload.get("status"),
                        str(payload.get("msg") or payload.get("message"))[:200],
                    )
                news_items: list[dict[str, Any]] = payload.get("news", [])
                logger.info(
                    "currents_api fetched %d articles for %s kw=%r",
                    len(news_items), label, keyword,
                )
                return news_items

            last_response = response
            if attempt == _RATE_LIMIT_RETRIES:
                break
            delay = _RATE_LIMIT_BACKOFF_S[min(attempt, len(_RATE_LIMIT_BACKOFF_S) - 1)]
            logger.warning(
                "currents_api 429 rate-limit for %s kw=%r — retry %d/%d after %.1fs",
                label,
                keyword,
                attempt + 1,
                _RATE_LIMIT_RETRIES,
                delay,
            )
            await asyncio.sleep(delay)
        assert last_response is not None
        last_response.raise_for_status()
        raise AssertionError("unreachable")

    async def _fetch_keyword(
        self, http: httpx.AsyncClient, keywords: str, label: str
    ) -> list[dict[str, Any]]:
        """Currents API treats commas as AND, not OR — so a 6-word keyword
        string returns 0 articles unless every word appears in the same piece.
        We do the OR ourselves: split by comma, fire one request per term in
        parallel, merge results. Dedup happens downstream in `save_to_db` via
        `url_hash`.
        """
        terms = [t.strip() for t in keywords.split(",") if t.strip()]
        if not terms:
            return []
        # return_exceptions: one refused term (429, a transient 5xx) used to
        # abort the whole gather, discarding every batch its siblings had
        # already downloaded and orphaning their tasks outside the client that
        # was about to close.
        batches = await asyncio.gather(
            *(self._fetch_single(http, term, label) for term in terms),
            return_exceptions=True,
        )
        merged: list[dict[str, Any]] = []
        failed: list[str] = []
        for term, batch in zip(terms, batches, strict=True):
            if isinstance(batch, BaseException):
                failed.append(term)
                continue
            merged.extend(batch)
        if failed:
            logger.warning(
                "currents_api %s: %d of %d terms failed (%s) — keeping the rest",
                label, len(failed), len(terms), ", ".join(failed),
            )
        logger.info(
            "currents_api %s total %d articles across %d terms",
            label, len(merged), len(terms),
        )
        return merged

    async def fetch_all(self, http: httpx.AsyncClient) -> list[dict[str, Any]]:
        """Fan out one Currents query per tradeable epic, return the merged list.

        Keywords are read live from `capital_com_epics.keyword` for rows with
        `tradeable=true`. Epics without a keyword string are skipped with a
        warning — the admin UI is the place to fill them in (manually or via
        the AI suggester). Queries run in parallel under `api_semaphore`.
        """
        session_factory = get_sessionmaker()
        async with session_factory() as session:
            tradeable = await get_tradeable_epics(session)
        if not tradeable:
            logger.warning("currents_api fetch_all: no tradeable epics")
            return []

        tasks: list[asyncio.Task[list[dict[str, Any]]]] = []
        for epic_row in tradeable:
            if not epic_row.keyword:
                logger.warning(
                    "currents_api fetch_all: epic %s has no keyword set — skipping",
                    epic_row.epic,
                )
                continue
            tasks.append(
                asyncio.create_task(
                    self._fetch_keyword(http, epic_row.keyword, epic_row.epic)
                )
            )
        if not tasks:
            return []
        batches = await asyncio.gather(*tasks, return_exceptions=True)
        merged: list[dict[str, Any]] = []
        for batch in batches:
            if isinstance(batch, BaseException):
                logger.warning(
                    "currents_api fetch_all: one epic failed — keeping the rest: %s",
                    batch,
                )
                continue
            merged.extend(batch)
        return merged

    async def save_to_db(
        self,
        news_items: list[dict[str, Any]],
        *,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        """Idempotent bulk insert via INSERT ... ON CONFLICT DO NOTHING.

        Dedup happens at three layers:
        1. In-Python: skip items with missing required fields, dedup the
           batch by url_hash.
        2. DB pre-query: filter out url_hashes already persisted, so we skip
           the expensive `parser.fetch(url)` call for known duplicates.
        3. ON CONFLICT DO NOTHING on commit: covers the race with a concurrent
           writer (e.g. another fetch endpoint running in parallel).

        Scraping the article bodies for `to_insert` runs as one
        `asyncio.gather`, bounded by the scrape_semaphore (so publishers
        don't see a thundering herd). `http` is optional for backwards
        compatibility with single-source callers — a fresh client is
        spun up locally if not provided.
        """
        prepared = self._prepare_rows(news_items)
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

            if http is None:
                async with httpx.AsyncClient() as owned_http:
                    rows = await self._scrape_rows(owned_http, to_insert)
            else:
                rows = await self._scrape_rows(http, to_insert)

            await session.execute(pg_insert(News).on_conflict_do_nothing(), rows)
            await session.commit()

    def _prepare_rows(
        self, news_items: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        prepared: dict[str, dict[str, Any]] = {}
        for item in news_items:
            title = item.get("title") or ""
            published = item.get("published")
            url = item.get("url") or ""
            if not published or not url:
                logger.info("Skipping item with missing required fields: %s", title)
                continue

            # Hash the canonical URL, not the raw one: Currents hands us the
            # same article utm-tagged, anchored and slash-suffixed, and a raw
            # hash let all three through as separate stories (run11-06).
            url_hash = hash_url(url)
            if url_hash in prepared:
                continue
            prepared[url_hash] = {
                "title": title,
                "description": item.get("description") or "",
                "published": published,
                "url": url,
                # Currents has no `source` field — the fallback wrote the
                # author's name into a column every reader takes for the
                # publisher. The domain is the publisher (run11-24).
                "source": _publisher_of(item),
                "url_hash": url_hash,
                "uuid_from_elements": self.create_uuid_for_news(
                    title=title, published=published, url=url
                ),
            }
        return prepared

    async def _scrape_rows(
        self,
        http: httpx.AsyncClient,
        to_insert: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        parser = NewsParser()
        now = datetime.now(UTC)
        # Scrape every body in parallel; semaphore inside parser.fetch caps
        # peak in-flight at news_scrape_concurrency.
        bodies = await asyncio.gather(
            *(parser.fetch(http, p["url"]) for p in to_insert)
        )
        return [
            {
                "uuid_from_elements": p["uuid_from_elements"],
                "url_hash": p["url_hash"],
                "url": _strip_nul(p["url"]),
                "title": _strip_nul(p["title"]),
                "snippet": _strip_nul(p["description"]),
                "full_text": _strip_nul(body) if body else None,
                "source": _strip_nul(p["source"]),
                "published_at": self.parse_published_datetime(p["published"]),
                "fetched_at": now,
            }
            for p, body in zip(to_insert, bodies, strict=True)
        ]

    @staticmethod
    def create_uuid_for_news(*, title: str, published: str, url: str) -> str:
        payload = f"{title}|{published}|{url}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def parse_published_datetime(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def verify_api_key(api_key: str) -> bool:
    """Does Currents accept this key? One smallest-possible search, no storage.

    Currents answers an unusable key with HTTP 401 or with a 200 whose body
    carries `status: error`, so both have to be read. Nothing about the key
    reaches the return value or the logs.
    """
    async with httpx.AsyncClient(timeout=_VERIFY_TIMEOUT_S) as http:
        response = await http.get(
            _SEARCH_URL,
            params={"keywords": "test", "language": "en", "page_size": 1},
            headers={"Authorization": api_key},
        )
    if response.status_code in _KEY_REJECTION_STATUSES:
        return False
    response.raise_for_status()
    payload = response.json()
    return payload.get("status") in (None, "ok")


async def main() -> None:
    client = CurrentApiClient(limit=10)
    async with httpx.AsyncClient() as http:
        merged = await client.fetch_all(http)
        if merged:
            await client.save_to_db(merged, http=http)


if __name__ == "__main__":
    asyncio.run(main())
