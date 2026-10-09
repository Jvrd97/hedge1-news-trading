# [review:need-review] security-hardening
# summary: unit — the article scraper refuses non-http(s) schemes and private
# addresses on every redirect hop, caps redirects, and caps the body it reads.
"""Unit: `NewsParser.fetch` cannot be steered into the internal network.

Article URLs come from a third-party news feed, so they are attacker-supplied.
Boundary: an `httpx.MockTransport` stands in for the network and a fake
resolver for DNS; the DB-backed blocklist is pre-seeded empty.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest
from src.news import parser as parser_module
from src.news.parser import MAX_BODY_BYTES, MAX_REDIRECTS, NewsParser

PUBLIC_IP = "93.184.216.34"
HOSTS: dict[str, list[str]] = {
    "news.example": [PUBLIC_IP],
    "other.example": [PUBLIC_IP],
    "internal.example": ["10.0.0.5"],
    "loopback.example": ["127.0.0.1"],
    "mixed.example": [PUBLIC_IP, "192.168.1.1"],
    "mapped.example": ["::ffff:127.0.0.1"],
}
ARTICLE_HTML = "<html><body><p>Oil rallies on supply cut</p></body></html>"


async def _fake_resolve(host: str) -> list[str]:
    return HOSTS.get(host, [])


def _parser() -> NewsParser:
    p = NewsParser(resolve=_fake_resolve)
    p._blocked = frozenset()
    return p


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def _no_block_writes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    recorded: list[str] = []

    async def _record(_self: NewsParser, url: str) -> None:
        recorded.append(url)

    monkeypatch.setattr(parser_module.NewsParser, "_record_block", _record)
    return recorded


async def test_public_article_is_fetched() -> None:
    async with _client(lambda r: httpx.Response(200, html=ARTICLE_HTML)) as http:
        text = await _parser().fetch(http, "https://news.example/a")
    assert text == "Oil rallies on supply cut"


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://news.example/a",
        "gopher://news.example/a",
        "http://loopback.example/a",
        "http://internal.example/a",
        "http://mixed.example/a",
        "http://mapped.example/a",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/a",
        "http://unresolvable.example/a",
    ],
)
async def test_unsafe_target_is_never_requested(url: str) -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, html=ARTICLE_HTML)

    async with _client(handler) as http:
        text = await _parser().fetch(http, url)
    assert text is None
    assert requested == []


async def test_redirect_into_private_network_is_not_followed() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.host)
        if request.url.host == "news.example":
            return httpx.Response(302, headers={"Location": "http://internal.example/admin"})
        return httpx.Response(200, html=ARTICLE_HTML)

    async with _client(handler) as http:
        text = await _parser().fetch(http, "https://news.example/a")
    assert text is None
    assert requested == ["news.example"]


async def test_public_redirect_is_followed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "news.example":
            return httpx.Response(301, headers={"Location": "https://other.example/b"})
        return httpx.Response(200, html=ARTICLE_HTML)

    async with _client(handler) as http:
        text = await _parser().fetch(http, "https://news.example/a")
    assert text == "Oil rallies on supply cut"


async def test_relative_redirect_is_resolved_against_the_current_url() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/a":
            return httpx.Response(302, headers={"Location": "/b"})
        return httpx.Response(200, html=ARTICLE_HTML)

    async with _client(handler) as http:
        text = await _parser().fetch(http, "https://news.example/a")
    assert text == "Oil rallies on supply cut"


async def test_redirect_loop_stops_after_the_cap() -> None:
    hops: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hops.append(str(request.url))
        return httpx.Response(302, headers={"Location": f"https://news.example/{len(hops)}"})

    async with _client(handler) as http:
        text = await _parser().fetch(http, "https://news.example/0")
    assert text is None
    assert len(hops) == MAX_REDIRECTS + 1


async def test_body_is_capped() -> None:
    oversized = "<p>" + "x" * (MAX_BODY_BYTES * 2) + "</p>"

    async with _client(lambda r: httpx.Response(200, html=oversized)) as http:
        text = await _parser().fetch(http, "https://news.example/a")
    assert text is not None
    assert len(text) <= MAX_BODY_BYTES
