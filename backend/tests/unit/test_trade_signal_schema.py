"""Unit tests: TradeSignal Pydantic schema validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from src.analysis.schemas import Direction, TradeSignal


def _valid(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "asset": "EURUSD",
        "direction": "BUY",
        "confidence": 0.85,
        "entry_offset_pct": 1.0,
        "take_profit_pct": 2.5,
        "stop_loss_pct": 1.5,
        "entry_price_estimate": 1.0802,
        "take_profit_price": 1.1018,
        "stop_loss_price": 1.0694,
        "reasoning": "Fed hike expected",
    }
    return base | overrides


def test_valid_buy_signal() -> None:
    sig = TradeSignal(**_valid())
    assert sig.direction == Direction.BUY
    assert sig.asset == "EURUSD"
    assert not sig.clamped  # defaults to False


def test_valid_sell_signal() -> None:
    sig = TradeSignal(**_valid(direction="SELL"))
    assert sig.direction == Direction.SELL


def test_valid_none_signal() -> None:
    sig = TradeSignal(**_valid(direction="NONE"))
    assert sig.direction == Direction.NONE


def test_direction_from_enum_member() -> None:
    sig = TradeSignal(**_valid(direction=Direction.BUY))
    assert sig.direction == Direction.BUY


def test_invalid_direction_raises() -> None:
    with pytest.raises(ValidationError):
        TradeSignal(**_valid(direction="MAYBE"))


def test_accepts_out_of_range_confidence() -> None:
    # Schema does not clamp -- that is done by clamp_signal() after parsing
    sig = TradeSignal(**_valid(confidence=99.0))
    assert sig.confidence == 99.0


def test_accepts_out_of_range_take_profit() -> None:
    sig = TradeSignal(**_valid(take_profit_pct=99.0))
    assert sig.take_profit_pct == 99.0


def test_clamped_field_defaults_false() -> None:
    sig = TradeSignal(**_valid())
    assert sig.clamped is False


def test_clamped_can_be_set_true() -> None:
    sig = TradeSignal(**_valid(clamped=True))
    assert sig.clamped is True


def test_model_copy_preserves_values() -> None:
    sig = TradeSignal(**_valid())
    copied = sig.model_copy(update={"confidence": 0.5, "clamped": True})
    assert copied.confidence == 0.5
    assert copied.clamped is True
    assert sig.confidence == 0.85  # original unchanged
