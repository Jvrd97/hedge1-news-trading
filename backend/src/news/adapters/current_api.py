# [review:need-review] news-themes
# summary: the fetch plans epic keywords, theme terms and optional categories
# round-robin under a per-tick request budget, pages through full result pages
# and retries a 429 with bounded backoff.
from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.news.concurrency import api_semaphore
from src.news.models import News
from src.news.parser import NewsParser
from src.news.repo import list_themes
from src.news.themes import split_search_terms
from src.news.url_key import hash_url
from src.shared.clients.capital_com.repo import get_tradeable_epics
from src.shared.config import Settings, get_settings, reveal
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://api.currentsapi.services/v1/search"
# Category filtering uses the v2 taxonomy (`economy_business_finance`, ...);
# v1 only knows the legacy names.
_SEARCH_URL_V2 = "https://api.currentsapi.services/v2/search"
# Currents rejects anything larger with 400 INVALID_QUERY on the Free tier.
_FREE_TIER_MAX_PAGE_SIZE = 20
# A 429 is retried a bounded number of times. Every retry spends the same
# daily quota as a fresh query, so the budget below counts retries too, and a
# 429 that survives the retries closes the budget for the rest of the tick.
_RATE_LIMIT_RETRIES = 2
_RATE_LIMIT_BACKOFF_S = (2.0, 5.0)
_FIRST_PAGE = 1
_REQUEST_TIMEOUT_S = 30.0

# Key check (settings page). Short timeout — the operator is waiting on it.
_VERIFY_TIMEOUT_S = 10.0
# Statuses that mean "read the key and refused it", as opposed to an outage.
_KEY_REJECTION_STATUSES = frozenset({401, 403})

_THEME_LABEL_PREFIX = "theme:"
_CATEGORY_LABEL_PREFIX = "category:"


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


class RequestBudget:
    """Per-tick allowance of Currents requests, retries included.

    The Free tier grants 1000 requests a day; with hourly ticks one runaway
    tick could otherwise spend the whole day's quota. `close()` is called when
    Currents keeps answering 429 — the daily quota is gone and every further
    request would only be refused.
    """

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self.used = 0
        self.denied = 0
        self._closed = False

    @property
    def exhausted(self) -> bool:
        return self._closed or self.used >= self.limit

    def try_take(self) -> bool:
        if self.exhausted:
            if self.denied == 0:
                logger.warning(
                    "currents_api request budget hit: used=%d limit=%d closed=%s"
                    " — skipping the remaining queries this tick",
                    self.used,
                    self.limit,
                    self._closed,
                )
            self.denied += 1
            return False
        self.used += 1
        return True

    def close(self) -> None:
        self._closed = True


@dataclass(frozen=True, slots=True)
class SearchQuery:
    """One Currents search. `label` names the source in logs: the epic code,
    `theme:<name>` or `category:<name>`."""

    label: str
    keywords: str | None = None
    category: str | None = None


@dataclass(frozen=True, slots=True)
class QuerySource:
    """Everything one epic, theme or category wants searched."""

    label: str
    queries: tuple[SearchQuery, ...]


def keyword_source(label: str, keywords: str) -> QuerySource:
    """Currents treats commas as AND, so a 6-word keyword string returns 0
    articles unless every word appears in the same piece. We do the OR
    ourselves: one query per comma-separated term."""
    return QuerySource(
        label=label,
        queries=tuple(
            SearchQuery(label=label, keywords=term) for term in split_search_terms(keywords)
        ),
    )


_SECONDS_PER_HOUR = 3600


def category_source(category: str) -> QuerySource:
    label = f"{_CATEGORY_LABEL_PREFIX}{category}"
    return QuerySource(label=label, queries=(SearchQuery(label=label, category=category),))


def plan_queries(sources: Sequence[QuerySource], start: int = 0) -> list[SearchQuery]:
    """Interleave sources round-robin and drop repeated searches.

    The request budget is spent in this order, so round-robin is what keeps a
    theme from starving behind an epic with ten keyword terms: every source
    gets its first query before any source gets its second. A term two
    sources share is searched once — the articles land in one table anyway.

    `start` rotates which source goes first. With more sources than the
    budget holds, a fixed order would cut the same tail every tick; the caller
    passes the hour so each source leads in turn.
    """
    if sources:
        shift = start % len(sources)
        sources = [*sources[shift:], *sources[:shift]]
    planned: list[SearchQuery] = []
    seen: set[tuple[str | None, str | None]] = set()
    depth = max((len(s.queries) for s in sources), default=0)
    for i in range(depth):
        for source in sources:
            if i >= len(source.queries):
                continue
            query = source.queries[i]
            key = (
                query.keywords.casefold() if query.keywords else None,
                query.category,
            )
            if key in seen:
                continue
            seen.add(key)
            planned.append(query)
    return planned


class CurrentApiClient:
    """Currents-API client + bulk persister.

    `fetch_all` plans one query per epic keyword term, per theme search term
    and per configured category, runs them in parallel under `api_semaphore`
    and a per-tick `RequestBudget`, and pages through results while pages come
    back full. `save_to_db` deduplicates by url_hash, scrapes article bodies
    via `asyncio.gather` under `scrape_semaphore`, then writes one bulk
    INSERT ... ON CONFLICT DO NOTHING. Callers pass in a shared
    `httpx.AsyncClient` so we don't create a new client per request.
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
        self.max_pages = self.settings.news_max_pages_per_term

    def _request(
        self, keyword: str | None, category: str | None, page: int
    ) -> tuple[str, dict[str, str | int]]:
        params: dict[str, str | int] = {"language": "en", "page_size": self.limit}
        if page != _FIRST_PAGE:
            params["page_number"] = page
        if keyword:
            params["keywords"] = keyword
        if category:
            params["category"] = category
            return _SEARCH_URL_V2, params
        return _SEARCH_URL, params

    async def _fetch_single(
        self,
        http: httpx.AsyncClient,
        keyword: str | None,
        label: str,
        *,
        page: int = _FIRST_PAGE,
        category: str | None = None,
        budget: RequestBudget | None = None,
    ) -> list[dict[str, Any]]:
        """One result page. Returns [] when the budget refuses the request."""
        url, params = self._request(keyword, category, page)
        last_response: httpx.Response | None = None
        for attempt in range(_RATE_LIMIT_RETRIES + 1):
            async with api_semaphore():
                # Taken inside the semaphore so the budget is spent in the
                # order requests actually go out (the planned round-robin).
                if budget is not None and not budget.try_take():
                    return []
                response = await http.get(
                    url, params=params, headers=self.headers, timeout=_REQUEST_TIMEOUT_S
                )
            if response.status_code != httpx.codes.TOO_MANY_REQUESTS:
                return self._read_page(response, label, keyword or category, page)

            last_response = response
            if attempt == _RATE_LIMIT_RETRIES:
                break
            delay = _RATE_LIMIT_BACKOFF_S[min(attempt, len(_RATE_LIMIT_BACKOFF_S) - 1)]
            logger.warning(
                "currents_api 429 rate-limit for %s q=%r page=%d — retry %d/%d after %.1fs",
                label,
                keyword or category,
                page,
                attempt + 1,
                _RATE_LIMIT_RETRIES,
                delay,
            )
            await asyncio.sleep(delay)
        assert last_response is not None
        logger.warning(
            "currents_api 429 persists for %s q=%r body=%r — closing the tick's budget",
            label,
            keyword or category,
            last_response.text[:200],
        )
        if budget is not None:
            budget.close()
        last_response.raise_for_status()
        raise AssertionError("unreachable")

    @staticmethod
    def _read_page(
        response: httpx.Response, label: str, query: str | None, page: int
    ) -> list[dict[str, Any]]:
        if response.is_error:
            # Currents API explains 4xx in the body ("invalid apikey",
            # quota exhausted, bad param); raise_for_status drops it.
            logger.error(
                "currents_api HTTP %d for %s q=%r body=%r",
                response.status_code,
                label,
                query,
                response.text[:500],
            )
        response.raise_for_status()
        payload = response.json()
        # A 200 carrying {"status": "error"} would otherwise surface as a quiet
        # "fetched 0 articles" and look like a slow news hour.
        if payload.get("status") not in (None, "ok"):
            logger.warning(
                "currents_api %s q=%r: HTTP 200 with status=%r msg=%r",
                label,
                query,
                payload.get("status"),
                str(payload.get("msg") or payload.get("message"))[:200],
            )
        news_items: list[dict[str, Any]] = payload.get("news", [])
        logger.info(
            "currents_api fetched %d articles for %s q=%r page=%d",
            len(news_items),
            label,
            query,
            page,
        )
        return news_items

    async def fetch_queries(
        self, http: httpx.AsyncClient, queries: Sequence[SearchQuery]
    ) -> list[dict[str, Any]]:
        """Run planned queries under one per-tick budget, breadth-first.

        Pages go out in rounds: page 1 of every query, then page 2 of the
        queries whose page 1 came back full, and so on up to `max_pages`. A
        short page means Currents has nothing more for that query. Rounds are
        what keep the budget fair — no query reads its third page while
        another has not been searched at all.

        `return_exceptions`: one refused request (429, a transient 5xx) must
        not abort the gather and discard what its siblings downloaded; a
        query that fails on a later page keeps its earlier pages.
        """
        budget = RequestBudget(self.settings.news_requests_per_tick)
        merged: list[dict[str, Any]] = []
        failed: list[str] = []
        active = list(queries)
        for page in range(_FIRST_PAGE, self.max_pages + _FIRST_PAGE):
            if not active or budget.exhausted:
                break
            batches = await asyncio.gather(
                *(
                    self._fetch_single(
                        http,
                        q.keywords,
                        q.label,
                        page=page,
                        category=q.category,
                        budget=budget,
                    )
                    for q in active
                ),
                return_exceptions=True,
            )
            still_full: list[SearchQuery] = []
            for query, batch in zip(active, batches, strict=True):
                if isinstance(batch, BaseException):
                    failed.append(f"{query.label}:{query.keywords or query.category}#p{page}")
                    continue
                merged.extend(batch)
                if len(batch) >= self.limit:
                    still_full.append(query)
            active = still_full
        if failed:
            logger.warning(
                "currents_api %d requests failed (%s) — keeping the rest",
                len(failed),
                ", ".join(failed),
            )
        logger.info(
            "currents_api total %d articles from %d queries; requests used=%d"
            " of budget=%d, denied=%d",
            len(merged),
            len(queries),
            budget.used,
            budget.limit,
            budget.denied,
        )
        return merged

    async def fetch_all(self, http: httpx.AsyncClient) -> list[dict[str, Any]]:
        """Search every tradeable epic's keywords, every enabled theme's terms
        and the configured categories; return the merged article list.

        Keywords are read live from `capital_com_epics.keyword` for rows with
        `tradeable=true`; epics without a keyword string are skipped with a
        warning. Themes come from `news_themes` (enabled only) — they are what
        catches a sector shock that names no tradeable instrument.
        """
        session_factory = get_sessionmaker()
        async with session_factory() as session:
            tradeable = await get_tradeable_epics(session)
            themes = await list_themes(session, enabled_only=True)

        sources: list[QuerySource] = []
        for epic_row in tradeable:
            if not epic_row.keyword:
                logger.warning(
                    "currents_api fetch_all: epic %s has no keyword set — skipping",
                    epic_row.epic,
                )
                continue
            sources.append(keyword_source(epic_row.epic, epic_row.keyword))
        for theme in themes:
            sources.append(keyword_source(f"{_THEME_LABEL_PREFIX}{theme.name}", theme.search_terms))
        for category in split_search_terms(self.settings.news_category_queries):
            sources.append(category_source(category))

        queries = plan_queries(sources, start=int(time.time() // _SECONDS_PER_HOUR))
        if not queries:
            logger.warning("currents_api fetch_all: nothing to search for")
            return []
        return await self.fetch_queries(http, queries)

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

    def _prepare_rows(self, news_items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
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
        bodies = await asyncio.gather(*(parser.fetch(http, p["url"]) for p in to_insert))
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
