"""Unit tests: parse_response is a pure function over raw GDELT JSON."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from src.news.adapters.gdelt import parse_response, url_hash

CASSETTE_PATH = Path(__file__).resolve().parents[1] / ".cassettes" / "gdelt_spy_response.json"


@pytest.fixture
def cassette_data() -> dict[str, object]:
    return json.loads(CASSETTE_PATH.read_text())  # type: ignore[return-value]


def test_parse_response_returns_two_articles(cassette_data: dict[str, object]) -> None:
    articles = parse_response(cassette_data)
    assert len(articles) == 2


def test_parse_response_url_hashes_are_sha256(cassette_data: dict[str, object]) -> None:
    articles = parse_response(cassette_data)
    for article in articles:
        assert article.url_hash == url_hash(article.url)
        assert len(article.url_hash) == 64


def test_parse_response_published_at_is_utc(cassette_data: dict[str, object]) -> None:
    articles = parse_response(cassette_data)
    for article in articles:
        assert article.published_at.tzinfo == UTC


def test_parse_response_seendate_parsed_correctly(cassette_data: dict[str, object]) -> None:
    articles = parse_response(cassette_data)
    # First article: seendate "20240115T120000Z"
    assert articles[0].published_at == datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC)


def test_parse_response_empty_articles() -> None:
    assert parse_response({}) == []
    assert parse_response({"articles": []}) == []
    assert parse_response({"articles": None}) == []


def test_parse_response_skips_items_without_url() -> None:
    data: dict[str, object] = {
        "articles": [{"title": "no url here", "seendate": "20240115T120000Z"}]
    }
    assert parse_response(data) == []


def test_parse_response_handles_bad_seendate() -> None:
    data: dict[str, object] = {
        "articles": [{"url": "https://example.com/x", "seendate": "BADDATE"}]
    }
    articles = parse_response(data)
    assert len(articles) == 1
    # Falls back to epoch
    assert articles[0].published_at == datetime(1970, 1, 1, tzinfo=UTC)


def test_parse_response_source_maps_to_domain(cassette_data: dict[str, object]) -> None:
    articles = parse_response(cassette_data)
    assert articles[0].source == "reuters.com"
    assert articles[1].source == "bloomberg.com"
