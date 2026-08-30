# [review:need-review] run11-06-news-dedup
# summary: unit tests for URL normalization and the hash it feeds into news.url_hash
"""One article served under several tagged URLs must hash to one key.

Run #11: the same piece arrived as a utm-tagged gizmodo link, a clean gizmodo
link and an aol syndication. `url_hash = sha256(raw_url)` treated all three as
distinct stories, so the pack carried three copies of one article.
"""

from __future__ import annotations

import pytest
from src.news.url_key import hash_url, normalize_url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # Campaign tags carry no identity — the same page is served either way.
        (
            "https://gizmodo.com/quantum-bitcoin?utm_source=twitter&utm_medium=social",
            "https://gizmodo.com/quantum-bitcoin",
        ),
        (
            "https://gizmodo.com/quantum-bitcoin?fbclid=IwAR123&gclid=abc",
            "https://gizmodo.com/quantum-bitcoin",
        ),
        # Scheme and host are case-insensitive per RFC 3986; the path is not.
        (
            "HTTPS://GIZMODO.com/Quantum-Bitcoin",
            "https://gizmodo.com/Quantum-Bitcoin",
        ),
        # Fragments are client-side anchors, never a different document.
        ("https://gizmodo.com/quantum-bitcoin#comments", "https://gizmodo.com/quantum-bitcoin"),
        # Trailing slash and default port are formatting, not identity.
        ("https://gizmodo.com/quantum-bitcoin/", "https://gizmodo.com/quantum-bitcoin"),
        ("https://gizmodo.com:443/quantum-bitcoin", "https://gizmodo.com/quantum-bitcoin"),
        # Real query parameters address a different document and must survive.
        (
            "https://example.com/article?id=42&page=2",
            "https://example.com/article?id=42&page=2",
        ),
        # Parameter order is not identity either, so it is made deterministic.
        (
            "https://example.com/article?page=2&id=42",
            "https://example.com/article?id=42&page=2",
        ),
    ],
)
def test_normalize_url_strips_only_what_is_not_identity(raw: str, expected: str) -> None:
    assert normalize_url(raw) == expected


def test_normalize_url_is_idempotent() -> None:
    """The backfill migration re-hashes rows that may already be normalized."""
    once = normalize_url("https://gizmodo.com/quantum-bitcoin/?utm_source=x#top")
    assert normalize_url(once) == once


def test_normalize_url_passes_through_unparseable_input() -> None:
    """A malformed URL still needs a stable key rather than an exception."""
    assert normalize_url("not a url") == "not a url"
    assert normalize_url("") == ""


def test_tagged_variants_share_one_hash() -> None:
    variants = [
        "https://gizmodo.com/quantum-bitcoin",
        "https://gizmodo.com/quantum-bitcoin/",
        "https://GIZMODO.com/quantum-bitcoin?utm_campaign=newsletter",
        "https://gizmodo.com/quantum-bitcoin#comments",
    ]
    assert len({hash_url(v) for v in variants}) == 1


def test_distinct_articles_keep_distinct_hashes() -> None:
    assert hash_url("https://gizmodo.com/a") != hash_url("https://gizmodo.com/b")
