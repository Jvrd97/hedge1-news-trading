"""Unit tests: url_hash is deterministic and correct."""

from __future__ import annotations

import hashlib

from src.news.adapters.gdelt import url_hash

_SAMPLE_URL = "https://reuters.com/markets/us/spy-etf-gains-2024-01-15"


def test_url_hash_is_64_hex_chars() -> None:
    assert len(url_hash(_SAMPLE_URL)) == 64
    assert all(c in "0123456789abcdef" for c in url_hash(_SAMPLE_URL))


def test_url_hash_is_deterministic() -> None:
    assert url_hash(_SAMPLE_URL) == url_hash(_SAMPLE_URL)


def test_url_hash_matches_sha256() -> None:
    expected = hashlib.sha256(_SAMPLE_URL.encode()).hexdigest()
    assert url_hash(_SAMPLE_URL) == expected


def test_url_hash_differs_for_different_urls() -> None:
    other = "https://bloomberg.com/news/sp500-2024-01-15"
    assert url_hash(_SAMPLE_URL) != url_hash(other)


def test_url_hash_empty_string_is_stable() -> None:
    # sha256("") is a well-known constant
    expected = hashlib.sha256(b"").hexdigest()
    assert url_hash("") == expected
