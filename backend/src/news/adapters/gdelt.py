from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

logger = logging.getLogger(__name__)

GDELT_API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
_SEENDATE_FMT = "%Y%m%dT%H%M%SZ"


def url_hash(url: str) -> str:
    """Stable SHA-256 hex digest of a URL; used as the deduplication key."""
    return hashlib.sha256(url.encode()).hexdigest()


def _parse_seendate(raw: str) -> datetime:
    try:
        return datetime.strptime(raw, _SEENDATE_FMT).replace(tzinfo=UTC)
    except ValueError:
        logger.warning("unparseable GDELT seendate %r, falling back to epoch", raw)
        return datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class GdeltArticle:
    url: str
    url_hash: str
    title: str
    snippet: str
    source: str
    published_at: datetime


def parse_response(data: dict[str, object]) -> list[GdeltArticle]:
    """Pure function: maps raw GDELT JSON payload to GdeltArticle list."""
    raw_articles = data.get("articles")
    if not isinstance(raw_articles, list):
        return []
    result: list[GdeltArticle] = []
    for item in raw_articles:
        if not isinstance(item, dict):
            continue
        raw_url = str(item.get("url") or "").strip()
        if not raw_url:
            continue
        result.append(
            GdeltArticle(
                url=raw_url,
                url_hash=url_hash(raw_url),
                title=str(item.get("title") or ""),
                snippet="",
                source=str(item.get("domain") or ""),
                published_at=_parse_seendate(str(item.get("seendate") or "19700101T000000Z")),
            )
        )
    return result


class GdeltClient:
    def __init__(self, client: httpx.AsyncClient, query: str) -> None:
        self._client = client
        self._query = query

    async def fetch_articles(self, max_records: int = 250) -> list[GdeltArticle]:
        try:
            response = await self._client.get(
                GDELT_API_URL,
                params={
                    "query": self._query,
                    "mode": "artlist",
                    "maxrecords": max_records,
                    "format": "json",
                    "sort": "DateDesc",
                },
                timeout=30.0,
            )
        except httpx.RequestError as exc:
            # Transport errors (timeout, DNS, TLS, network) — GDELT is third
            # party and unreliable; fail-soft so analysis can still run on
            # whatever's already in the news table.
            logger.warning("GDELT transport error -- skipping this run: %s", exc)
            return []
        if response.status_code == 429:
            logger.warning("GDELT rate-limited (429); skipping this run")
            return []
        if response.status_code >= 500:
            logger.warning("GDELT %d -- skipping this run", response.status_code)
            return []
        response.raise_for_status()
        raw = response.text.strip()
        if not raw:
            logger.info("GDELT returned empty response (no articles in window)")
            return []
        try:
            data: dict[str, object] = response.json()
        except ValueError:
            logger.warning("GDELT returned non-JSON body, skipping: %.120s", raw)
            return []
        articles = parse_response(data)
        logger.info("GDELT fetched %d articles", len(articles))
        return articles
