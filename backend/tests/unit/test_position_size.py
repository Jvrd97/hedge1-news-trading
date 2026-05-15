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


def test_basic_sizing() -> None:
    # notional = 1000 * 0.10 * 1.0 = 100; size = 100 / 100 = 1
    assert _size() == Decimal("1")


def test_confidence_scales_size_down() -> None:
    # notional = 1000 * 0.10 * 0.5 = 50; size = 50 / 100 = 0.5 (step 0.1)
    assert _size(confidence="0.5", step="0.1") == Decimal("0.5")


def test_rounds_down_to_deal_step() -> None:
    # notional = 100; raw = 100 / 30 = 3.333...; step 1 -> 3
    assert _size(mid="30", step="1") == Decimal("3")


def test_max_position_pct_caps_notional() -> None:
    # 25% of 2000 at confidence 1.0, mid 50 -> notional 500, size 10
    assert _size(equity="2000", pct="0.25", mid="50") == Decimal("10")


def test_tiny_notional_rounds_to_zero() -> None:
    # notional = 1000 * 0.10 * 0.001 = 0.1; raw = 0.1 / 5440 ≈ 1.8e-5; step 0.1 -> 0
    assert _size(confidence="0.001", mid="5440", step="0.1") == Decimal("0")


def test_non_positive_price_returns_zero() -> None:
    assert _size(mid="0") == Decimal("0")
    assert _size(mid="-5") == Decimal("0")
