# [review:need-review] run11-17-domain-blocklist
# summary: unit test for the domain key the scraper blocklist is built on.
"""Unit: the scraper blocklist counts refusals per publisher, not per URL.

Keyed by URL the counter could never pass 1 — an ingested article is scraped
exactly once in its life — so `block_scraper` (`block_score > 3`) was
unreachable and Bloomberg cost a fresh timeout on every link it published.
"""

from __future__ import annotations

from src.news.parser import _domain_of


def test_domain_of_collapses_a_publishers_urls_to_one_key() -> None:
    same = {
        _domain_of("https://www.bloomberg.com/news/articles/a?utm_source=x"),
        _domain_of("https://bloomberg.com/news/videos/b"),
        _domain_of("http://www.Bloomberg.com/c"),
    }

    assert same == {"bloomberg.com"}


def test_domain_of_handles_an_empty_url() -> None:
    assert _domain_of("") == ""
