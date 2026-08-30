"""Unit: the consilium pack feeds scraped `full_text` (capped) to the agents,
falling back to the Currents snippet when the scrape was blocked.

Why: agents reasoning off a one-line snippet produce shallow takes; the full
article body is the real signal. The body is capped because the pack is resent
on every turn and would otherwise blow the daily LLM cost cap (ADR-0015).
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.analysis.consilium.moderator import _render_context
from src.analysis.schemas import ClassifiedNewsItem
from src.analysis.services import _FULLTEXT_PROMPT_CAP, _consilium_body
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote


def _item(*, full_text: str | None) -> ClassifiedNewsItem:
    return ClassifiedNewsItem(
        news_id=1,
        title="Fed holds rates",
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
    assert _consilium_body(_item(full_text=None)) == "short snippet"


def test_body_falls_back_to_snippet_when_full_text_empty() -> None:
    assert _consilium_body(_item(full_text="")) == "short snippet"


def test_render_context_includes_body_text() -> None:
    quote = Quote(
        bid=Decimal("100"),
        ask=Decimal("101"),
        fetched_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )
    news_items = [
        ("Fed holds rates", "the full body of the article here", "BUY", Decimal("0.8")),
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
