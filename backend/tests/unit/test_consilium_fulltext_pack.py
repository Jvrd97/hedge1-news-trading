"""Unit: the consilium pack feeds scraped `full_text` (capped) to the agents,
falling back to the Currents snippet when the scrape was blocked.

Why: agents reasoning off a one-line snippet produce shallow takes; the full
article body is the real signal. The body is capped because the pack is resent
on every turn and would otherwise blow the daily LLM cost cap (ADR-0015).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from src.analysis.consilium.moderator import _render_context
from src.analysis.schemas import ClassifiedNewsItem, PackItem
from src.analysis.services import _FULLTEXT_PROMPT_CAP, _consilium_body, _dedupe_by_title
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote


def _item(
    *,
    full_text: str | None = None,
    news_id: int = 1,
    title: str = "Fed holds rates",
) -> ClassifiedNewsItem:
    return ClassifiedNewsItem(
        news_id=news_id,
        title=title,
        snippet="short snippet",
        direction="BUY",
        confidence=Decimal("0.8"),
        published_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
        full_text=full_text,
    )


def test_body_uses_full_text_capped() -> None:
    body = "F" * (_FULLTEXT_PROMPT_CAP + 500)
    out = _consilium_body(_item(full_text=body))
    assert len(out) == _FULLTEXT_PROMPT_CAP
    assert out == "F" * _FULLTEXT_PROMPT_CAP


def test_body_falls_back_to_snippet_when_full_text_none() -> None:
    """The fallback is marked: a blocked scrape must not read as a full piece."""
    out = _consilium_body(_item(full_text=None))
    assert out == "[TEASER ONLY - article body unavailable] short snippet"


def test_body_falls_back_to_snippet_when_full_text_empty() -> None:
    out = _consilium_body(_item(full_text=""))
    assert out == "[TEASER ONLY - article body unavailable] short snippet"


def test_body_with_neither_text_nor_snippet_is_labelled_headline_only() -> None:
    item = _item(full_text=None)
    bare = replace(item, snippet="")
    assert _consilium_body(bare) == "[HEADLINE ONLY - no body or teaser available]"


def test_render_context_includes_body_text() -> None:
    quote = Quote(
        bid=Decimal("100"),
        ask=Decimal("101"),
        fetched_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )
    news_items = [
        PackItem(
            title="Fed holds rates",
            body="the full body of the article here",
            direction="BUY",
            confidence=Decimal("0.8"),
        ),
    ]
    rendered = _render_context("GOLD", news_items, quote, None, None)
    assert "Fed holds rates" in rendered
    assert "the full body of the article here" in rendered


def test_render_context_includes_the_price_series() -> None:
    """ADR-0024 promises the seats a 24-bar window; the moderator accepted
    `bars` and then never rendered them, leaving agents with four numbers."""
    quote = Quote(
        bid=Decimal("100"),
        ask=Decimal("101"),
        fetched_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )
    bars = [
        Candle(
            epic="GOLD",
            ts=datetime(2026, 5, 20, 10, 0, tzinfo=UTC),
            resolution="HOUR",
            open=Decimal("99"),
            high=Decimal("102"),
            low=Decimal("98"),
            close=Decimal("101"),
            volume=None,
        )
    ]

    rendered = _render_context("GOLD", [], quote, None, None, bars)

    assert "Recent hourly bars" in rendered
    assert "C=101" in rendered
    # Without bars the block degrades explicitly rather than vanishing.
    assert "(no bars)" in _render_context("GOLD", [], quote, None, None)


def test_syndicated_copies_collapse_into_one_pack_entry() -> None:
    """One article served under three URLs must not read as three sources.

    Run #11: the same Kyle Torpey piece arrived from gizmodo (utm-tagged),
    gizmodo (clean) and aol, and the consilium saw three identical BUY 0.80
    blocks for what was a single story.
    """
    items = [
        _item(news_id=1, title="The First Quantum-Resistant Bitcoin Transaction"),
        _item(news_id=2, title="the first quantum-resistant  bitcoin transaction "),
        _item(news_id=3, title="Fed holds rates"),
    ]

    kept = _dedupe_by_title(items)

    assert [i.news_id for i in kept] == [1, 3]
