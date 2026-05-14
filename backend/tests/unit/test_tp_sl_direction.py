"""Unit tests: _tp_sl_on_correct_side — TP/SL side correctness per direction."""

from __future__ import annotations

from decimal import Decimal

from src.analysis.api import Direction
from src.risk.services import _tp_sl_on_correct_side

_ENTRY = Decimal("100")


def test_buy_tp_above_sl_below_is_correct() -> None:
    assert _tp_sl_on_correct_side(
        Direction.BUY, _ENTRY, Decimal("110"), Decimal("95")
    )


def test_buy_tp_below_entry_rejected() -> None:
    assert not _tp_sl_on_correct_side(
        Direction.BUY, _ENTRY, Decimal("90"), Decimal("95")
    )


def test_buy_sl_above_entry_rejected() -> None:
    assert not _tp_sl_on_correct_side(
        Direction.BUY, _ENTRY, Decimal("110"), Decimal("105")
    )


def test_sell_tp_below_sl_above_is_correct() -> None:
    assert _tp_sl_on_correct_side(
        Direction.SELL, _ENTRY, Decimal("90"), Decimal("105")
    )


def test_sell_flipped_levels_rejected() -> None:
    assert not _tp_sl_on_correct_side(
        Direction.SELL, _ENTRY, Decimal("110"), Decimal("95")
    )


def test_none_direction_always_rejected() -> None:
    assert not _tp_sl_on_correct_side(
        Direction.NONE, _ENTRY, Decimal("110"), Decimal("95")
    )
