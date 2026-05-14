"""Unit tests: clamp_signal() correctness for all four numeric fields."""

from __future__ import annotations

from src.analysis.schemas import (
    CONFIDENCE_MAX,
    CONFIDENCE_MIN,
    ENTRY_OFFSET_MAX,
    ENTRY_OFFSET_MIN,
    STOP_LOSS_MAX,
    STOP_LOSS_MIN,
    TAKE_PROFIT_MAX,
    TAKE_PROFIT_MIN,
    Direction,
    TradeSignal,
    clamp_signal,
)


def _make(**overrides: object) -> TradeSignal:
    defaults: dict[str, object] = {
        "asset": "EURUSD",
        "direction": Direction.BUY,
        "confidence": 0.8,
        "entry_offset_pct": 1.0,
        "take_profit_pct": 2.0,
        "stop_loss_pct": 1.5,
        "entry_price_estimate": 1.0802,
        "take_profit_price": 1.1018,
        "stop_loss_price": 1.0694,
        "reasoning": "test",
    }
    return TradeSignal(**(defaults | overrides))


def test_no_clamp_when_all_in_range() -> None:
    sig = _make()
    result, was_clamped = clamp_signal(sig)
    assert not was_clamped
    assert result.confidence == 0.8
    assert result.entry_offset_pct == 1.0
    assert result.take_profit_pct == 2.0
    assert result.stop_loss_pct == 1.5
    assert not result.clamped


def test_clamp_confidence_above_max() -> None:
    sig = _make(confidence=2.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.confidence == CONFIDENCE_MAX
    assert result.clamped


def test_clamp_confidence_below_min() -> None:
    sig = _make(confidence=-0.5)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.confidence == CONFIDENCE_MIN


def test_clamp_entry_offset_above_max() -> None:
    sig = _make(entry_offset_pct=100.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.entry_offset_pct == ENTRY_OFFSET_MAX


def test_clamp_entry_offset_below_min() -> None:
    sig = _make(entry_offset_pct=-1.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.entry_offset_pct == ENTRY_OFFSET_MIN


def test_clamp_take_profit_above_max() -> None:
    sig = _make(take_profit_pct=99.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.take_profit_pct == TAKE_PROFIT_MAX


def test_clamp_take_profit_below_min() -> None:
    sig = _make(take_profit_pct=0.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.take_profit_pct == TAKE_PROFIT_MIN


def test_clamp_stop_loss_above_max() -> None:
    sig = _make(stop_loss_pct=99.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.stop_loss_pct == STOP_LOSS_MAX


def test_clamp_stop_loss_below_min() -> None:
    sig = _make(stop_loss_pct=0.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.stop_loss_pct == STOP_LOSS_MIN


def test_clamp_multiple_fields_simultaneously() -> None:
    sig = _make(confidence=5.0, take_profit_pct=99.0, stop_loss_pct=0.0)
    result, was_clamped = clamp_signal(sig)
    assert was_clamped
    assert result.confidence == CONFIDENCE_MAX
    assert result.take_profit_pct == TAKE_PROFIT_MAX
    assert result.stop_loss_pct == STOP_LOSS_MIN
    # unchanged field is preserved
    assert result.entry_offset_pct == 1.0


def test_clamp_original_signal_is_not_mutated() -> None:
    sig = _make(confidence=99.0)
    _, _ = clamp_signal(sig)
    assert sig.confidence == 99.0  # Pydantic model is immutable; model_copy creates new instance


def test_clamp_direction_preserved() -> None:
    sig = _make(direction=Direction.SELL, confidence=99.0)
    result, _ = clamp_signal(sig)
    assert result.direction == Direction.SELL
