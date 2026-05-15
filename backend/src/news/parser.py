from __future__ import annotations

import hashlib
import logging
from html.parser import HTMLParser

import httpx
from sqlalchemy import select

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


class NewsParser:
    async def fetch(self, url: str | None) -> str | None:
        """Fetch article URL and return extracted plain text, or None on failure."""
        if not url:
            return None
        try:
            async with httpx.AsyncClient(
                headers=_BROWSER_HEADERS,
                timeout=FETCH_TIMEOUT,
                follow_redirects=True,
            ) as client:
                response = await client.get(url)
        except (httpx.TimeoutException, httpx.RequestError) as exc:
            logger.warning("fetch skipped %s: %s", url, exc)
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
        session_factory = get_sessionmaker()
        async with session_factory() as session:
            stmt = select(URLWhitelistEntry).where(URLWhitelistEntry.url == url)
            result = await session.execute(stmt)
            entry = result.scalar_one_or_none()
            if entry:
                entry.block_score += 1
            else:
                entry = URLWhitelistEntry(
                    url=url,
                    url_hash=hashlib.sha256(url.encode("utf-8")).hexdigest(),
                    block_score=1,
                )
                session.add(entry)
            await session.commit()
            logger.info("block_score for %s: %d", url, entry.block_score)
