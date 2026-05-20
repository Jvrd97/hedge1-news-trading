"""Unit: consilium vote confidence is normalized into [0, 1].

Models are inconsistent about scale — DeepSeek sometimes returns `75` (percent)
instead of `0.75`. The verdict column is NUMERIC(5,4) (abs < 10), so an
un-normalized 75 overflows on commit and kills the whole synth wave. Normalize
at the single parse point so both the persisted verdict and the aggregated
synthesis confidence stay in range.
"""

from __future__ import annotations

from decimal import Decimal

from src.analysis.adapters.openai import _vote_from_parsed


def _vote(confidence: object):
    return _vote_from_parsed(
        {"direction": "BUY", "confidence": confidence, "rationale": "r"},
        model="m",
        tokens_in=1,
        tokens_out=1,
        cost_usd=Decimal("0"),
        raw_response={},
    )


def test_percent_scale_confidence_is_rescaled() -> None:
    assert _vote(75).confidence == Decimal("0.75")


def test_fractional_confidence_passes_through() -> None:
    assert _vote(0.8).confidence == Decimal("0.8")


def test_confidence_is_clamped_to_one() -> None:
    # 150 -> 1.5 after /100, then clamped to 1.0.
    assert _vote(150).confidence == Decimal("1")


def test_missing_confidence_stays_none() -> None:
    assert _vote(None).confidence is None
