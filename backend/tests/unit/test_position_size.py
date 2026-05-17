"""Unit tests: _compute_size — confidence scaling + deal-step rounding (zero I/O)."""

from __future__ import annotations

from decimal import Decimal

from src.risk.services import _compute_size


def _size(
    equity: str = "1000",
    pct: str = "0.10",
    confidence: str = "1.0",
    mid: str = "100",
    step: str = "1",
) -> Decimal:
    return _compute_size(
        equity=Decimal(equity),
        max_position_pct=Decimal(pct),
        confidence=Decimal(confidence),
        mid_price=Decimal(mid),
        deal_size_step=Decimal(step),
    )


# NOTE: `_compute_size` currently multiplies notional by a flat demo factor of
# 100 (see _DEMO_NOTIONAL_MULTIPLIER in src/risk/services.py). The expectations
# below incorporate that multiplier. When per-epic sizing is introduced, the
# multiplier disappears and these expected values shrink by 100×.


def test_basic_sizing() -> None:
    # notional = 1000 * 0.10 * 1.0 * 100 = 10_000; size = 10_000 / 100 = 100
    assert _size() == Decimal("100")


def test_confidence_scales_size_down() -> None:
    # notional = 1000 * 0.10 * 0.5 * 100 = 5_000; size = 5_000 / 100 = 50
    assert _size(confidence="0.5", step="0.1") == Decimal("50.0")


def test_rounds_down_to_deal_step() -> None:
    # notional = 10_000; raw = 10_000 / 30 = 333.33...; step 1 -> 333
    assert _size(mid="30", step="1") == Decimal("333")


def test_max_position_pct_caps_notional() -> None:
    # 25% of 2000 at confidence 1.0, mid 50, ×100 -> notional 50_000, size 1000
    assert _size(equity="2000", pct="0.25", mid="50") == Decimal("1000")


def test_tiny_notional_rounds_to_zero() -> None:
    # notional = 1000 * 0.10 * 0.001 * 100 = 10; raw = 10 / 5440 ≈ 0.0018;
    # step 0.1 -> 0
    assert _size(confidence="0.001", mid="5440", step="0.1") == Decimal("0")


def test_non_positive_price_returns_zero() -> None:
    assert _size(mid="0") == Decimal("0")
    assert _size(mid="-5") == Decimal("0")
