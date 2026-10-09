# [review:need-review] news-themes
# summary: Currents fetch — round-robin planning, pagination, 429 retry,
# per-tick request budget, theme and category queries.
"""The wider news fetch, against a fake httpx transport.

What these lock down:
  * every source (epic, theme, category) gets its first query before any gets
    a second, and a term two sources share is searched once
  * a full page leads to the next page, a short page stops, `max_pages` caps
  * a 429 is retried with the configured backoff; a persistent one closes the
    tick's budget so later queries stop spending quota
  * the per-tick request budget is never exceeded
  * enabled themes' search terms are actually queried by `fetch_all`
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from src.news import concurrency
from src.news.adapters import current_api
from src.news.adapters.current_api import (
    _RATE_LIMIT_BACKOFF_S,
    _RATE_LIMIT_RETRIES,
    CurrentApiClient,
    QuerySource,
    RequestBudget,
    SearchQuery,
    category_source,
    keyword_source,
    plan_queries,
)
from src.shared.config import Settings, get_settings

PAGE_SIZE = 2
MAX_PAGES = 3


def _article(n: int) -> dict[str, Any]:
    return {
        "title": f"t{n}",
        "description": "d",
        "published": "2026-10-09 10:00:00 +0000",
        "url": f"https://example.com/{n}",
    }


@dataclass
class FakeCurrents:
    """Answers each search with `pages[keyword][page-1]` articles; records
    every request it sees."""

    pages: dict[str, list[int]] = field(default_factory=dict)
    statuses: list[int] = field(default_factory=list)
    requests: list[httpx.Request] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.statuses:
            status = self.statuses.pop(0)
            if status != httpx.codes.OK:
                return httpx.Response(status, json={"status": "error"})
        query = request.url.params.get("keywords") or request.url.params.get("category", "")
        page = int(request.url.params.get("page_number", "1"))
        counts = self.pages.get(query, [])
        count = counts[page - 1] if page <= len(counts) else 0
        news = [_article(page * 100 + i) for i in range(count)]
        return httpx.Response(200, json={"status": "ok", "news": news, "page": page})

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    def queried(self) -> list[str]:
        return [
            r.url.params.get("keywords") or f"category:{r.url.params.get('category')}"
            for r in self.requests
        ]


@pytest.fixture
def settings_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    monkeypatch.setenv("NEWS_MAX_PAGES_PER_TERM", str(MAX_PAGES))
    monkeypatch.setenv("NEWS_API_CONCURRENCY", "1")
    get_settings.cache_clear()
    concurrency.reset()
    yield
    get_settings.cache_clear()
    concurrency.reset()


@pytest.fixture
def delays(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(current_api.asyncio, "sleep", _fake_sleep)
    return recorded


def _client(budget: int = 100) -> CurrentApiClient:
    settings = get_settings().model_copy(update={"news_requests_per_tick": budget})
    return CurrentApiClient(limit=PAGE_SIZE, settings=settings)


# ── planning ────────────────────────────────────────────────────────────────


def test_plan_is_round_robin_across_sources() -> None:
    sources = [
        keyword_source("GOLD", "gold, gold price, bullion"),
        keyword_source("theme:AI", "AI rewrite software"),
        category_source("economy_business_finance"),
    ]

    planned = plan_queries(sources)

    assert [(q.label, q.keywords or q.category) for q in planned] == [
        ("GOLD", "gold"),
        ("theme:AI", "AI rewrite software"),
        ("category:economy_business_finance", "economy_business_finance"),
        ("GOLD", "gold price"),
        ("GOLD", "bullion"),
    ]


def test_plan_searches_a_shared_term_once() -> None:
    sources = [
        keyword_source("NVDA", "Nvidia, AI chip demand"),
        keyword_source("theme:capex", "ai chip demand, data center spending"),
    ]

    planned = [q.keywords for q in plan_queries(sources)]

    assert planned == ["Nvidia", "ai chip demand", "data center spending"]


def test_empty_sources_plan_nothing() -> None:
    assert plan_queries([QuerySource(label="X", queries=())]) == []


# ── pagination ──────────────────────────────────────────────────────────────


async def test_full_pages_lead_to_the_next_until_a_short_one(settings_env: None) -> None:
    fake = FakeCurrents(pages={"oil": [PAGE_SIZE, 1, PAGE_SIZE]})
    async with fake.client() as http:
        items = await _client().fetch_queries(http, [SearchQuery(label="OIL", keywords="oil")])

    assert len(items) == PAGE_SIZE + 1
    assert [r.url.params.get("page_number", "1") for r in fake.requests] == ["1", "2"]


async def test_pagination_stops_at_max_pages(settings_env: None) -> None:
    fake = FakeCurrents(pages={"oil": [PAGE_SIZE] * (MAX_PAGES + 2)})
    async with fake.client() as http:
        items = await _client().fetch_queries(http, [SearchQuery(label="OIL", keywords="oil")])

    assert len(fake.requests) == MAX_PAGES
    assert len(items) == PAGE_SIZE * MAX_PAGES


async def test_a_failed_later_page_keeps_the_earlier_ones(
    settings_env: None, delays: list[float]
) -> None:
    # Page 1 succeeds full, page 2 answers 500.
    fake = FakeCurrents(
        pages={"oil": [PAGE_SIZE]}, statuses=[httpx.codes.OK, httpx.codes.INTERNAL_SERVER_ERROR]
    )
    async with fake.client() as http:
        items = await _client().fetch_queries(http, [SearchQuery(label="OIL", keywords="oil")])

    assert len(items) == PAGE_SIZE


# ── 429 handling ────────────────────────────────────────────────────────────


async def test_429_is_retried_with_backoff(settings_env: None, delays: list[float]) -> None:
    too_many = httpx.codes.TOO_MANY_REQUESTS
    fake = FakeCurrents(
        pages={"oil": [1]}, statuses=[too_many] * _RATE_LIMIT_RETRIES + [httpx.codes.OK]
    )
    async with fake.client() as http:
        items = await _client()._fetch_single(http, "oil", "OIL")

    assert len(items) == 1
    assert len(fake.requests) == _RATE_LIMIT_RETRIES + 1
    assert delays == list(_RATE_LIMIT_BACKOFF_S[:_RATE_LIMIT_RETRIES])


async def test_persistent_429_raises_and_closes_the_budget(
    settings_env: None, delays: list[float]
) -> None:
    fake = FakeCurrents(statuses=[httpx.codes.TOO_MANY_REQUESTS] * 10)
    budget = RequestBudget(limit=100)
    async with fake.client() as http:
        with pytest.raises(httpx.HTTPStatusError):
            await _client()._fetch_single(http, "oil", "OIL", budget=budget)
        # The quota is gone: the next query must not reach the network.
        assert await _client()._fetch_single(http, "gold", "GOLD", budget=budget) == []

    assert len(fake.requests) == _RATE_LIMIT_RETRIES + 1
    assert budget.exhausted


# ── request budget ──────────────────────────────────────────────────────────


async def test_request_budget_caps_a_tick(settings_env: None) -> None:
    budget_limit = 3
    fake = FakeCurrents(pages={"a": [PAGE_SIZE, PAGE_SIZE], "b": [1], "c": [1], "d": [1]})
    queries = [SearchQuery(label=k.upper(), keywords=k) for k in ("a", "b", "c", "d")]
    async with fake.client() as http:
        await _client(budget=budget_limit).fetch_queries(http, queries)

    assert len(fake.requests) == budget_limit
    # Round-robin order: first pages go out before any second page.
    assert fake.queried() == ["a", "b", "c"]


# ── fetch_all: themes and categories are queried ───────────────────────────


@dataclass
class _Epic:
    epic: str
    keyword: str | None


@dataclass
class _Theme:
    name: str
    search_terms: str


async def test_fetch_all_queries_theme_terms_and_categories(
    settings_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    @asynccontextmanager
    async def _session() -> AsyncIterator[object]:
        yield object()

    async def _tradeable(_session: object) -> list[_Epic]:
        return [_Epic("ADBE", "Adobe"), _Epic("GOLD", None)]

    async def _themes(_session: object, *, enabled_only: bool = False) -> list[_Theme]:
        assert enabled_only
        return [_Theme("AI disrupts proprietary software", "AI rewrite software, Adobe")]

    monkeypatch.setattr(current_api, "get_sessionmaker", lambda: _session)
    monkeypatch.setattr(current_api, "get_tradeable_epics", _tradeable)
    monkeypatch.setattr(current_api, "list_themes", _themes)
    # Hour 0: the planned order starts with the first source, as listed.
    monkeypatch.setattr(current_api.time, "time", lambda: 0.0)

    settings = get_settings().model_copy(
        update={"news_category_queries": "economy_business_finance"}
    )
    client = CurrentApiClient(limit=PAGE_SIZE, settings=settings)
    fake = FakeCurrents(pages={"AI rewrite software": [1], "Adobe": [1]})
    async with fake.client() as http:
        items = await client.fetch_all(http)

    assert fake.queried() == [
        "Adobe",
        "AI rewrite software",
        "category:economy_business_finance",
    ]
    category_request = fake.requests[-1]
    assert category_request.url.path == "/v2/search"
    assert len(items) == 2


def test_rotation_lets_every_source_lead_in_turn() -> None:
    sources = [
        QuerySource(label=name, queries=(SearchQuery(label=name, keywords=name),))
        for name in ("a", "b", "c")
    ]
    assert [q.keywords for q in plan_queries(sources, start=1)] == ["b", "c", "a"]
    assert [q.keywords for q in plan_queries(sources, start=5)] == ["c", "a", "b"]
