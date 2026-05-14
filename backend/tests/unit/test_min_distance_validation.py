"""Unit tests: _meets_min_distance — broker min-distance rule (zero I/O)."""

from __future__ import annotations

from decimal import Decimal

from src.risk.services import _meets_min_distance

_ENTRY = Decimal("100")
_MIN = Decimal("1")


def test_accept_when_both_far_enough() -> None:
    assert _meets_min_distance(_ENTRY, Decimal("105"), Decimal("95"), _MIN)


def test_accept_exactly_at_min_distance() -> None:
    assert _meets_min_distance(_ENTRY, Decimal("101"), Decimal("99"), _MIN)


def test_reject_when_take_profit_too_close() -> None:
    assert not _meets_min_distance(_ENTRY, Decimal("100.5"), Decimal("95"), _MIN)


def test_reject_when_stop_loss_too_close() -> None:
    assert not _meets_min_distance(_ENTRY, Decimal("105"), Decimal("99.5"), _MIN)
