# [review:need-review] run11-03-price-precision
# summary: indicator math plus the degenerate-window guard that keeps RSI/SMA
# from reporting neutral constants on empty, zeroed or flat close series.
"""Pure technical-indicator math over closing prices.

These live in `prices/` because OHLC is the source of truth — every consumer
(synthesizer, dashboards, risk) computes derived series from the same closes.

All functions are Decimal-based: floats would drift relative to the stored
prices. Each raises ``ValueError`` when the window is shorter than required —
silently returning a stale value would mask data-shortage bugs upstream.
"""

from __future__ import annotations

from decimal import Decimal

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")
_TWO = Decimal("2")


def sma(closes: list[Decimal], period: int) -> Decimal:
    """Simple moving average over the last ``period`` closes."""
    if len(closes) < period:
        raise ValueError(f"sma needs >= {period} closes, got {len(closes)}")
    window = closes[-period:]
    return sum(window, _ZERO) / Decimal(period)


def ema(closes: list[Decimal], period: int) -> Decimal:
    """Exponential moving average. Seeded with the SMA of the first ``period``
    values, then smoothed with multiplier ``2/(period+1)`` per Wilder."""
    if len(closes) < period:
        raise ValueError(f"ema needs >= {period} closes, got {len(closes)}")
    multiplier = _TWO / Decimal(period + 1)
    value = sum(closes[:period], _ZERO) / Decimal(period)
    for close in closes[period:]:
        value = (close - value) * multiplier + value
    return value


def rsi(closes: list[Decimal], period: int) -> Decimal:
    """Relative Strength Index (simple, non-Wilder smoothing). Needs
    ``period + 1`` closes to derive ``period`` deltas. Returns a value in
    ``[0, 100]``."""
    if len(closes) < period + 1:
        raise ValueError(f"rsi needs >= {period + 1} closes, got {len(closes)}")
    # Closes arrive oldest-first, so the deltas must come off the TAIL: indexing
    # from the head described the start of the window and ignored the most
    # recent bars entirely (24 hourly closes -> RSI of "-24h..-10h").
    window = closes[-(period + 1) :]
    deltas = [window[i] - window[i - 1] for i in range(1, period + 1)]
    gains = sum((d for d in deltas if d > _ZERO), _ZERO)
    losses = sum((-d for d in deltas if d < _ZERO), _ZERO)
    if losses == _ZERO:
        return _HUNDRED if gains > _ZERO else Decimal("50")
    if gains == _ZERO:
        return _ZERO
    rs = (gains / Decimal(period)) / (losses / Decimal(period))
    return _HUNDRED - (_HUNDRED / (Decimal("1") + rs))


def is_degenerate_window(closes: list[Decimal]) -> bool:
    """True when a close series carries no price information to read.

    Three shapes qualify: an empty window, a window holding a non-positive
    close (what a sub-cent instrument looked like while prices were stored as
    ``Numeric(18,4)``), and a perfectly flat window. On all three the formulas
    still answer — RSI 50, SMA 0 — and those constants are indistinguishable
    downstream from a genuine neutral reading.
    """
    if not closes:
        return True
    if min(closes) <= _ZERO:
        return True
    return len(set(closes)) == 1


def rsi_or_none(closes: list[Decimal], period: int) -> Decimal | None:
    """RSI, or ``None`` when the window is too short or degenerate. Callers that
    render `n/a` for missing indicators want this instead of :func:`rsi`."""
    if len(closes) < period + 1 or is_degenerate_window(closes):
        return None
    return rsi(closes, period)


def sma_or_none(closes: list[Decimal], period: int) -> Decimal | None:
    """SMA, or ``None`` when the window is too short or degenerate."""
    if len(closes) < period or is_degenerate_window(closes):
        return None
    return sma(closes, period)
