"""Unit tests: _compute_size — confidence scaling + deal-step rounding (zero I/O).

`_compute_size` is now a pure helper that takes a pre-resolved `leverage`
Decimal. Per-epic leverage lookup lives in the async `_resolve_leverage`
helper exercised by the risk integration tests, so this module can keep
running without a Postgres testcontainer.
"""

from __future__ import annotations

from decimal import Decimal

from src.risk.services import _compute_size


def _size(
    equity: str = "1000",
    pct: str = "0.10",
    confidence: str = "1.0",
    mid: str = "100",
    step: str = "1",
    leverage: str = "20",
) -> Decimal:
    return _compute_size(
        equity=Decimal(equity),
        max_position_pct=Decimal(pct),
        confidence=Decimal(confidence),
        mid_price=Decimal(mid),
        deal_size_step=Decimal(step),
        leverage=Decimal(leverage),
    )


def test_basic_sizing() -> None:
    # notional = 1000 * 0.10 * 1.0 * 20 = 2_000; size = 2_000 / 100 = 20
    assert _size() == Decimal("20")


def test_confidence_scales_size_down() -> None:
    # notional = 1000 * 0.10 * 0.5 * 20 = 1_000; size = 1_000 / 100 = 10
    assert _size(confidence="0.5", step="0.1") == Decimal("10.0")


def test_rounds_down_to_deal_step() -> None:
    # notional = 2_000; raw = 2_000 / 30 = 66.66...; step 1 -> 66
    assert _size(mid="30", step="1") == Decimal("66")


def test_max_position_pct_caps_notional() -> None:
    # 25% of 2000 at confidence 1.0, mid 50, x20 -> notional 10_000, size 200
    assert _size(equity="2000", pct="0.25", mid="50") == Decimal("200")


def test_tiny_notional_rounds_to_zero() -> None:
    # notional = 1000 * 0.10 * 0.001 * 20 = 2; raw = 2 / 5440 ≈ 0.00037;
    # step 0.1 -> 0
    assert _size(confidence="0.001", mid="5440", step="0.1") == Decimal("0")


def test_non_positive_price_returns_zero() -> None:
    assert _size(mid="0") == Decimal("0")
    assert _size(mid="-5") == Decimal("0")


def test_leverage_scales_notional() -> None:
    # Doubling leverage doubles the resulting size (linear in notional).
    base = _size(leverage="10")
    doubled = _size(leverage="20")
    assert doubled == base * 2
