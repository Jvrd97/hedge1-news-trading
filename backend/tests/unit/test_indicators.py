"""Unit: pure indicator math (SMA / EMA / RSI). No HTTP, no DB."""

from __future__ import annotations

from decimal import Decimal

import pytest
from src.prices.indicators import ema, rsi, sma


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
