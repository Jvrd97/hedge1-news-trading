# [review:need-review] run11-06-news-dedup
# summary: CurrentApiClient._prepare_rows collapses tagged variants of one URL
"""Ingestion must not persist one article three times.

`_prepare_rows` keys the batch by `url_hash`; before run11-06 that hash was
sha256 of the raw Currents URL, so a utm-tagged copy and a clean copy of the
same page both survived into the news table.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from src.news.adapters.current_api import CurrentApiClient
from src.shared.config import Settings, get_settings


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[CurrentApiClient]:
    """CurrentApiClient refuses to init without a Currents key; nothing here
    touches the network or the DB, so a dummy key is enough.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("CURRENT_API_KEY", "test-currents-key")
    get_settings.cache_clear()
    yield CurrentApiClient()
    get_settings.cache_clear()


def _item(url: str, *, title: str = "Quantum-resistant bitcoin") -> dict[str, Any]:
    return {
        "title": title,
        "description": "teaser",
        "published": "2026-08-30 10:00:00 +0000",
        "url": url,
        "author": "gizmodo",
    }


def test_tagged_variants_collapse_into_one_row(client: CurrentApiClient) -> None:
    prepared = client._prepare_rows(
        [
            _item("https://gizmodo.com/quantum-bitcoin"),
            _item("https://gizmodo.com/quantum-bitcoin/?utm_source=twitter"),
            _item("https://GIZMODO.com/quantum-bitcoin#comments"),
        ]
    )

    assert len(prepared) == 1
    # The first occurrence wins, and it keeps its original URL for scraping.
    assert next(iter(prepared.values()))["url"] == "https://gizmodo.com/quantum-bitcoin"


def test_distinct_articles_stay_separate(client: CurrentApiClient) -> None:
    prepared = client._prepare_rows(
        [
            _item("https://gizmodo.com/quantum-bitcoin", title="Quantum"),
            _item("https://gizmodo.com/fed-holds-rates", title="Fed holds"),
        ]
    )

    assert len(prepared) == 2
