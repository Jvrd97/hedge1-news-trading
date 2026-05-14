"""Unit tests: Quote DTO — mid() midpoint arithmetic."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.shared.dto.quote import Quote


def _quote(bid: str, ask: str) -> Quote:
    return Quote(bid=Decimal(bid), ask=Decimal(ask), fetched_at=datetime.now(UTC))


def test_mid_is_average_of_bid_and_ask() -> None:
    assert _quote("5432.0", "5433.0").mid() == Decimal("5432.5")


def test_mid_when_bid_equals_ask() -> None:
    assert _quote("100.0", "100.0").mid() == Decimal("100.0")


def test_mid_keeps_decimal_precision() -> None:
    # No float drift — Decimal arithmetic only.
    assert _quote("1.0001", "1.0003").mid() == Decimal("1.0002")


def test_quote_is_frozen() -> None:
    quote = _quote("1.0", "2.0")
    try:
        quote.bid = Decimal("9.0")  # type: ignore[misc]
    except AttributeError:
        return
    raise AssertionError("Quote should be immutable (frozen dataclass)")
