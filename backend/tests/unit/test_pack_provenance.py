# [review:need-review] run11-11-source-and-date-in-pack
# summary: the consilium/synth pack must name the publisher and the article age
"""Unit: provenance in the news pack — publisher domain and publication date.

Why: run #11 handed the seats bare `[BUY 0.80] <title>` blocks. A Reuters wire
and a personal blog reprint read identically, and nothing in the prompt carried
a single timestamp, so a three-day-old piece weighed the same as one filed ten
minutes ago. `News.source` is not the fix — Currents puts the *author* there
("Kyle Torpey"); the publisher lives in the URL host.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.analysis.adapters.openai import _format_news_pack, _format_weighted_vote
from src.analysis.consilium.moderator import _render_context
from src.analysis.schemas import ClassifiedNewsItem, PackItem
from src.analysis.services import _pack_items, _source_domain
from src.shared.dto.quote import Quote

_PUBLISHED = datetime(2026, 5, 20, 9, 30, tzinfo=UTC)


def _classified(
    *,
    url: str = "https://www.reuters.com/markets/gold-2026?utm_source=x",
    source: str = "Kyle Torpey",
    news_id: int = 1,
    title: str = "Fed holds rates",
) -> ClassifiedNewsItem:
    return ClassifiedNewsItem(
        news_id=news_id,
        title=title,
        snippet="short snippet",
        direction="BUY",
        confidence=Decimal("0.8"),
        published_at=_PUBLISHED,
        full_text="the full body of the article here",
        url=url,
        source=source,
    )


def _pack_item(*, source: str = "reuters.com") -> PackItem:
    return PackItem(
        title="Fed holds rates",
        body="the full body of the article here",
        direction="BUY",
        confidence=Decimal("0.8"),
        source=source,
        published_at=_PUBLISHED,
    )


def _quote() -> Quote:
    return Quote(
        bid=Decimal("100"),
        ask=Decimal("101"),
        fetched_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )


def test_source_domain_strips_scheme_www_and_query() -> None:
    assert _source_domain("https://www.reuters.com/markets/gold?utm_source=x") == (
        "reuters.com"
    )
    assert _source_domain("http://Blog.Example.CO.UK/post") == "blog.example.co.uk"


def test_source_domain_falls_back_when_url_is_unusable() -> None:
    """A missing or malformed URL must degrade explicitly, not print an empty
    field the seats would read as a redacted source."""
    assert _source_domain("") == "(unknown source)"
    assert _source_domain("not a url") == "(unknown source)"


def test_pack_item_source_is_the_domain_not_the_author() -> None:
    """`News.source` carries the byline; printing it as the source is what made
    run #11 unable to tell a wire service from a blog."""
    items = _pack_items([_classified()])

    assert len(items) == 1
    assert items[0].source == "reuters.com"
    assert items[0].published_at == _PUBLISHED
    assert items[0].body == "the full body of the article here"


def test_render_context_names_the_publisher_and_the_publication_date() -> None:
    rendered = _render_context("GOLD", [_pack_item()], _quote(), None, None)

    assert "reuters.com" in rendered
    assert _PUBLISHED.isoformat() in rendered


def test_render_context_carries_the_quote_timestamp() -> None:
    """Without it the seats have no clock at all: they cannot tell whether the
    quote is contemporaneous with the news they are reading."""
    rendered = _render_context("GOLD", [], _quote(), None, None)

    assert "2026-05-20T12:00:00+00:00" in rendered


def test_format_news_pack_names_the_publisher_and_the_publication_date() -> None:
    rendered = _format_news_pack([_pack_item()])

    assert "reuters.com" in rendered
    assert _PUBLISHED.isoformat() in rendered


def test_weighted_vote_still_tallies_over_pack_items() -> None:
    buy = _pack_item()
    sell = PackItem(
        title="Dollar surges",
        body="body",
        direction="SELL",
        confidence=Decimal("0.6"),
        source="ft.com",
        published_at=_PUBLISHED,
    )

    rendered = _format_weighted_vote([buy, sell])

    assert "0.80" in rendered
    assert "0.60" in rendered
