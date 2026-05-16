"""Module-level semaphores for the parallel Phase 0 news fetch+scrape.

Mirror of `src/analysis/concurrency.py` for the news ingestion side. Two
lazy `asyncio.Semaphore`s — one per external surface (Currents API,
publisher article scraping) — sized from the corresponding settings on
first use. Both shield Phase 0 from thundering-herd behaviour on a single
tick: the API one keeps us inside the Currents rate limit, the scrape one
bounds open sockets and is polite to publishers.

`reset()` clears the cached instances so tests can rebuild them after
monkeypatching settings.
"""

from __future__ import annotations

import asyncio

from src.shared.config import get_settings

_scrape_sem: asyncio.Semaphore | None = None
_api_sem: asyncio.Semaphore | None = None


def scrape_semaphore() -> asyncio.Semaphore:
    global _scrape_sem
    if _scrape_sem is None:
        _scrape_sem = asyncio.Semaphore(
            get_settings().news_scrape_concurrency
        )
    return _scrape_sem


def api_semaphore() -> asyncio.Semaphore:
    global _api_sem
    if _api_sem is None:
        _api_sem = asyncio.Semaphore(get_settings().news_api_concurrency)
    return _api_sem


def reset() -> None:
    global _scrape_sem, _api_sem
    _scrape_sem = None
    _api_sem = None
