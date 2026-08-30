# [review:need-review] run11-08-preflight-gates
# summary: unit tests for the spread arithmetic that keeps untradeable
# instruments away from the consilium and from the broker.
"""Unit: an instrument whose round trip costs more than the thesis can earn.

Run #11 sent BTTUSD (bid 2.844E-7 / ask 2.989E-7, ~5% round trip) through a
full three-seat consilium. All three agents independently concluded the spread
was disqualifying — after nineteen CLI calls and minutes of wall time. That is
arithmetic, not judgement, and it belongs in a guard before the deliberation.

The same number gates the broker side: a take-profit sitting inside the bid/ask
loses money even when the direction call is right.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.shared.dto.quote import Quote

# The configured default; instruments above it never reach a seat.
MAX_SPREAD_PCT = Decimal("0.02")


def _quote(bid: str, ask: str) -> Quote:
    return Quote(
        bid=Decimal(bid),
        ask=Decimal(ask),
        fetched_at=datetime(2026, 8, 30, 18, 0, tzinfo=UTC),
    )


def test_microcap_spread_is_measured_as_a_fraction_of_mid() -> None:
    # The real BTTUSD quote from run #11.
    spread = _quote("2.844E-7", "2.989E-7").spread_pct()

    assert Decimal("0.049") < spread < Decimal("0.051")
    assert spread > MAX_SPREAD_PCT, "must be refused before the consilium runs"


def test_liquid_instrument_passes_the_gate() -> None:
    # EURUSD-like: a fraction of a basis point.
    assert _quote("1.0850", "1.0851").spread_pct() < MAX_SPREAD_PCT


def test_test_fixture_spread_stays_under_the_threshold() -> None:
    """The 100/101 fixture used across the suite is 0.995% — deliberately
    below the 2% default, so tightening the threshold to 1% would silently
    disable half the integration tests."""
    assert _quote("100", "101").spread_pct() < MAX_SPREAD_PCT


def test_degenerate_quote_does_not_divide_by_zero() -> None:
    """A zeroed mid is a data fault (see run11-03), not a free trade."""
    assert _quote("0", "0").spread_pct() == Decimal("0")

