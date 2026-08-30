from __future__ import annotations

import hashlib
import logging
from html.parser import HTMLParser
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from src.news.concurrency import scrape_semaphore
from src.news.models import URLWhitelistEntry
from src.shared.db.session import get_sessionmaker

logger = logging.getLogger(__name__)

_BROWSER_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Connection": "keep-alive",
}

_SKIP_TAGS: frozenset[str] = frozenset(
    {"script", "style", "nav", "header", "footer", "noscript", "aside", "iframe"}
)

FETCH_TIMEOUT: float = 10.0


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip_depth: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            text = data.strip()
            if text:
                self._parts.append(text)

    def get_text(self) -> str:
        return " ".join(self._parts)


def _domain_of(url: str) -> str:
    """Publisher host, lowercased and without the www prefix."""
    host = urlsplit(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


class NewsParser:
    """Article-body scraper. One instance per tick is enough — the actual
    socket pool lives in the shared `httpx.AsyncClient` the caller passes
    into `fetch()`.

    Phase 0 parallelisation: callers wrap `fetch()` in `asyncio.gather`;
    the `scrape_semaphore()` inside caps peak in-flight requests so
    publishers don't see a thundering herd from one tick.

    Refusals are counted per DOMAIN, not per URL. Keyed by URL the counter
    could never pass 1 — an ingested article is scraped exactly once in its
    life — so `block_scraper` was unreachable and Bloomberg cost ten seconds
    of timeout on every new link it published (run11-17).
    """

    def __init__(self) -> None:
        # Loaded once per tick; a domain blocked mid-tick still gets tried
        # until the next one, which is cheaper than a SELECT per URL.
        self._blocked: frozenset[str] | None = None

    async def _blocked_domains(self) -> frozenset[str]:
        if self._blocked is None:
            session_factory = get_sessionmaker()
            async with session_factory() as session:
                rows = await session.execute(
                    select(URLWhitelistEntry.url).where(
                        URLWhitelistEntry.block_scraper.is_(True)
                    )
                )
                self._blocked = frozenset(rows.scalars().all())
            if self._blocked:
                logger.info(
                    "scraper blocklist: %d domains (%s)",
                    len(self._blocked),
                    ", ".join(sorted(self._blocked)[:5]),
                )
        return self._blocked

    async def fetch(
        self, http: httpx.AsyncClient, url: str | None
    ) -> str | None:
        """Fetch article URL via the shared client and return extracted
        plain text, or None on failure.

        Per-call request still gets a fresh timeout (FETCH_TIMEOUT) and
        the browser-emulating headers — these are request-level overrides
        on top of whatever the shared client is configured with.
        """
        if not url:
            return None
        domain = _domain_of(url)
        if domain in await self._blocked_domains():
            logger.info("fetch skipped %s: domain is blocklisted", domain)
            return None
        async with scrape_semaphore():
            try:
                response = await http.get(
                    url,
                    headers=_BROWSER_HEADERS,
                    timeout=FETCH_TIMEOUT,
                    follow_redirects=True,
                )
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                logger.warning("fetch skipped %s: %s", url, exc)
                # A timeout is the most expensive refusal there is — ten
                # seconds each — so it counts toward the block like a 403.
                await self._record_block(url)
                return None

        if not response.is_success:
            logger.warning("fetch failed %s: HTTP %d", url, response.status_code)
            await self._record_block(url)
            return None

        extractor = _TextExtractor()
        extractor.feed(response.text)
        text = extractor.get_text()
        return text if text else None

    async def _record_block(self, url: str) -> None:
        """Count one refusal against the publisher's domain."""
        domain = _domain_of(url)
        if not domain:
            return
        session_factory = get_sessionmaker()
        async with session_factory() as session:
            stmt = select(URLWhitelistEntry).where(URLWhitelistEntry.url == domain)
            result = await session.execute(stmt)
            entry = result.scalar_one_or_none()
            if entry:
                entry.block_score += 1
            else:
                entry = URLWhitelistEntry(
                    url=domain,
                    url_hash=hashlib.sha256(domain.encode("utf-8")).hexdigest(),
                    block_score=1,
                )
                session.add(entry)
            await session.commit()
            logger.info("block_score for %s: %d", domain, entry.block_score)
