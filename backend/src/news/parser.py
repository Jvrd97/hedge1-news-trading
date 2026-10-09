# [review:need-review] security-hardening
# summary: article scraper — http(s) only, every hop (initial URL and each
# redirect) must resolve to public addresses, bounded redirects, capped body.
"""Article-body scraper for news URLs.

The URLs come from a third-party feed, so they are untrusted input. Before any
request — the first one and every redirect hop — the host is resolved and each
address must be globally routable: no loopback, private, link-local (cloud
metadata), reserved or multicast targets. Redirects are followed by hand so
that check runs per hop, and the body is streamed with a hard size cap.

Residual gap: httpx resolves the host again when it connects, so a DNS answer
that changes between the check and the connect (rebinding) is not covered.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import socket
from collections.abc import Awaitable, Callable
from html.parser import HTMLParser
from typing import Final
from urllib.parse import urljoin, urlsplit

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
# Publisher redirect chains (tracking hop, canonical URL, consent wall) are
# short; anything longer is a loop or an attempt to walk the check.
MAX_REDIRECTS: Final[int] = 5
# An article page is well under this; past it the rest is not worth memory.
MAX_BODY_BYTES: Final[int] = 2 * 1024 * 1024
_ALLOWED_SCHEMES: Final[frozenset[str]] = frozenset({"http", "https"})
_DEFAULT_ENCODING: Final[str] = "utf-8"

Resolver = Callable[[str], Awaitable[list[str]]]


class UnsafeUrlError(ValueError):
    """The URL's scheme or resolved address is not one the scraper may reach."""


async def _system_resolve(host: str) -> list[str]:
    """Every address the OS resolver returns for `host`."""
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, None, type=socket.SOCK_STREAM
    )
    return [str(info[4][0]) for info in infos]


def _is_public_address(address: str) -> bool:
    """True for a globally routable unicast address."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def _assert_public_url(url: str, resolve: Resolver) -> None:
    """Raise `UnsafeUrlError` unless `url` is http(s) to public addresses only."""
    parts = urlsplit(url)
    if parts.scheme.lower() not in _ALLOWED_SCHEMES:
        raise UnsafeUrlError(f"scheme {parts.scheme!r} not allowed")
    host = parts.hostname
    if not host:
        raise UnsafeUrlError("no host")
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            addresses = await resolve(host)
        except OSError as exc:
            raise UnsafeUrlError(f"cannot resolve {host}: {exc}") from exc
    if not addresses:
        raise UnsafeUrlError(f"{host} resolves to nothing")
    if not all(_is_public_address(a) for a in addresses):
        raise UnsafeUrlError(f"{host} resolves to a non-public address")


async def _read_capped(response: httpx.Response) -> bytes:
    """The body, truncated at `MAX_BODY_BYTES` without reading past it."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        remaining = MAX_BODY_BYTES - size
        if len(chunk) >= remaining:
            chunks.append(chunk[:remaining])
            logger.info("fetch truncated %s at %d bytes", response.url, MAX_BODY_BYTES)
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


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

    def __init__(self, *, resolve: Resolver = _system_resolve) -> None:
        # Loaded once per tick; a domain blocked mid-tick still gets tried
        # until the next one, which is cheaper than a SELECT per URL.
        self._blocked: frozenset[str] | None = None
        self._resolve = resolve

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
                status_code, body = await self._get_following_redirects(http, url)
            except UnsafeUrlError as exc:
                # Not the publisher's fault — no block score.
                logger.warning("fetch refused %s: %s", url, exc)
                return None
            except (httpx.TimeoutException, httpx.RequestError) as exc:
                logger.warning("fetch skipped %s: %s", url, exc)
                # A timeout is the most expensive refusal there is — ten
                # seconds each — so it counts toward the block like a 403.
                await self._record_block(url)
                return None

        if body is None:
            logger.warning("fetch failed %s: HTTP %d", url, status_code)
            await self._record_block(url)
            return None

        extractor = _TextExtractor()
        extractor.feed(body)
        text = extractor.get_text()
        return text if text else None

    async def _get_following_redirects(
        self, http: httpx.AsyncClient, url: str
    ) -> tuple[int, str | None]:
        """GET `url`, vetting every hop. Returns (status, body text or None).

        Redirects are followed here rather than by httpx so that each target is
        checked before it is contacted. The body is None for a non-success
        final status.
        """
        current = url
        for _hop in range(MAX_REDIRECTS + 1):
            await _assert_public_url(current, self._resolve)
            async with http.stream(
                "GET",
                current,
                headers=_BROWSER_HEADERS,
                timeout=FETCH_TIMEOUT,
                follow_redirects=False,
            ) as response:
                location = response.headers.get("location")
                if response.is_redirect and location:
                    current = urljoin(str(response.url), location)
                    continue
                if not response.is_success:
                    return response.status_code, None
                raw = await _read_capped(response)
                encoding = response.charset_encoding or _DEFAULT_ENCODING
                try:
                    return response.status_code, raw.decode(encoding, errors="replace")
                except LookupError:
                    return response.status_code, raw.decode(_DEFAULT_ENCODING, errors="replace")
        raise UnsafeUrlError(f"more than {MAX_REDIRECTS} redirects")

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
