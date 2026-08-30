# [review:need-review] run11-03-price-precision
# summary: indicator unit tests; adds coverage for degenerate close windows.
"""Unit: pure indicator math (SMA / EMA / RSI). No HTTP, no DB."""

from __future__ import annotations

from decimal import Decimal

import pytest
from src.prices.indicators import (
    ema,
    is_degenerate_window,
    rsi,
    rsi_or_none,
    sma,
    sma_or_none,
)


def _d(values: list[str | int]) -> list[Decimal]:
    return [Decimal(v) for v in values]


# ── SMA ──────────────────────────────────────────────────────────────────────


def test_sma_returns_arithmetic_mean_of_last_period_closes() -> None:
    # SMA(5) over [1..5] is 3
    result = sma(_d([1, 2, 3, 4, 5]), period=5)
    assert result == Decimal("3")


def test_sma_uses_only_last_period_values_when_window_longer() -> None:
    # SMA(3) over [1,2,3,4,5,6] is mean(4,5,6) = 5
    result = sma(_d([1, 2, 3, 4, 5, 6]), period=3)
    assert result == Decimal("5")


def test_sma_raises_value_error_when_history_shorter_than_period() -> None:
    with pytest.raises(ValueError):
        sma(_d([1, 2]), period=3)


# ── EMA ──────────────────────────────────────────────────────────────────────


def test_ema_with_constant_series_equals_that_constant() -> None:
    # constant series → EMA is the constant
    result = ema(_d([10, 10, 10, 10, 10]), period=3)
    assert result == Decimal("10")


def test_ema_raises_value_error_when_history_shorter_than_period() -> None:
    with pytest.raises(ValueError):
        ema(_d([1, 2]), period=5)


def test_ema_follows_classic_smoothing_formula() -> None:
    # period=3 → multiplier = 2/(3+1) = 0.5
    # seed = SMA([1,2,3]) = 2
    # ema after 4 = (4 - 2) * 0.5 + 2 = 3
    # ema after 5 = (5 - 3) * 0.5 + 3 = 4
    result = ema(_d([1, 2, 3, 4, 5]), period=3)
    assert result == Decimal("4")


# ── RSI ──────────────────────────────────────────────────────────────────────


def test_rsi_monotonically_increasing_series_pins_to_100() -> None:
    # all gains, zero losses → RSI = 100
    closes = _d(list(range(1, 17)))  # 16 values, monotonic up
    assert rsi(closes, period=14) == Decimal("100")


def test_rsi_monotonically_decreasing_series_pins_to_zero() -> None:
    # all losses, zero gains → RSI = 0
    closes = _d(list(range(20, 4, -1)))  # 16 values, monotonic down
    assert rsi(closes, period=14) == Decimal("0")


def test_rsi_equal_gains_and_losses_equals_fifty() -> None:
    # Alternating +1 / -1 over the window: avg_gain == avg_loss → RSI = 50.
    # 15 closes => 14 period changes, 7 up and 7 down.
    closes = _d([100, 101, 100, 101, 100, 101, 100, 101, 100, 101, 100, 101, 100, 101, 100])
    assert rsi(closes, period=14) == Decimal("50")


def test_rsi_uses_only_last_period_values_when_window_longer() -> None:
    """RSI must describe the END of the window, not its start.

    Closes arrive oldest-first. Indexing the deltas from the head made a
    24-bar window report on "-24h..-10h" and ignore every recent bar: the
    series below rises for 15 bars and then falls for 9, which the old code
    scored as a pinned-to-100 uptrend.
    """
    closes = _d(list(range(1, 16)) + list(range(14, 5, -1)))  # 15 up, 9 down
    result = rsi(closes, period=14)

    assert result < Decimal("50"), "recent decline must dominate the reading"
    # Head-indexed math would have returned exactly 100 here.
    assert result != Decimal("100")


def test_rsi_raises_value_error_when_history_short() -> None:
    # need period + 1 closes (one extra for the first delta)
    with pytest.raises(ValueError):
        rsi(_d([1, 2, 3]), period=14)


# ── degenerate windows ───────────────────────────────────────────────────────

_ZEROED = _d(["0.0000"] * 25)
_FLAT = _d(["205.5"] * 25)
_HEALTHY = _d([str(200 + i) for i in range(25)])


def test_degenerate_window_flags_empty_series() -> None:
    assert is_degenerate_window([]) is True


def test_degenerate_window_flags_zeroed_closes() -> None:
    # What Numeric(18,4) left of a sub-cent instrument before this ticket.
    assert is_degenerate_window(_ZEROED) is True


def test_degenerate_window_flags_flat_series() -> None:
    assert is_degenerate_window(_FLAT) is True


def test_degenerate_window_accepts_a_moving_series() -> None:
    assert is_degenerate_window(_HEALTHY) is False


def test_rsi_or_none_returns_none_on_zeroed_closes() -> None:
    # rsi() itself would answer a confident 50 here.
    assert rsi_or_none(_ZEROED, period=14) is None


def test_rsi_or_none_returns_none_on_flat_series() -> None:
    assert rsi_or_none(_FLAT, period=14) is None


def test_rsi_or_none_returns_none_when_history_short() -> None:
    assert rsi_or_none(_HEALTHY[:5], period=14) is None


def test_rsi_or_none_matches_rsi_on_a_healthy_window() -> None:
    assert rsi_or_none(_HEALTHY, period=14) == rsi(_HEALTHY, period=14)


def test_sma_or_none_returns_none_on_zeroed_closes() -> None:
    # sma() itself would answer 0 here, which reads as a real price downstream.
    assert sma_or_none(_ZEROED, period=20) is None


def test_sma_or_none_returns_none_on_flat_series() -> None:
    assert sma_or_none(_FLAT, period=20) is None


def test_sma_or_none_returns_none_when_history_short() -> None:
    assert sma_or_none(_HEALTHY[:5], period=20) is None


def test_sma_or_none_matches_sma_on_a_healthy_window() -> None:
    assert sma_or_none(_HEALTHY, period=20) == sma(_HEALTHY, period=20)


def test_indicators_survive_a_sub_cent_instrument() -> None:
    """A BTTUSD-scale series is not degenerate — only a rounded-to-zero one is."""
    closes = _d([f"0.000000{2840 + i}" for i in range(25)])

    assert is_degenerate_window(closes) is False
    assert rsi_or_none(closes, period=14) == Decimal("100")
    assert sma_or_none(closes, period=20) is not None
