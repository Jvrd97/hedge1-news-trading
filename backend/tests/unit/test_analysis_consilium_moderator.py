"""Unit: consilium.Moderator — single-agent scaffold (consilium-02).

Verifies the moderator wraps the existing OpenAIClient.synthesize call into a
ConsiliumResult: one Turn, one Verdict, the original Synthesis untouched, and
`degraded=True` flag with reason `single_agent_scaffold`. Also pins the
turn-count hard cap (25 — enforced as a guardrail even though the
single-agent path can never approach it).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from src.analysis.consilium import (
    GPT_AGENT,
    HARD_CAP_TURNS,
    ConsiliumResult,
    Moderator,
)
from src.analysis.schemas import Synthesis


def _synth(
    *,
    direction: str = "BUY",
    confidence: Decimal | None = Decimal("0.78"),
    rationale: str | None = "macro tailwind for US500",
    raw: dict[str, Any] | None = None,
) -> Synthesis:
    raw_response = raw or {
        "direction": direction,
        "confidence": float(confidence) if confidence is not None else None,
        "rationale": rationale,
    }
    return Synthesis(
        asset="US500",
        direction=direction,
        confidence=confidence,
        rationale=rationale,
        entry_price_estimate=Decimal("5800.0") if direction != "NONE" else None,
        take_profit_price=Decimal("5850.0") if direction != "NONE" else None,
        stop_loss_price=Decimal("5760.0") if direction != "NONE" else None,
        quote_fetched_at=datetime(2026, 5, 19, 10, 0, tzinfo=UTC),
        model="gpt-5.5",
        raw_response=raw_response,
        latency_ms=420,
        cost_usd=Decimal("0.0123"),
    )


def test_hard_cap_is_twenty_five_total_turns() -> None:
    assert HARD_CAP_TURNS == 25


async def test_single_agent_run_returns_one_turn_and_one_verdict() -> None:
    synth = _synth()
    fake_openai = AsyncMock()
    fake_openai.synthesize.return_value = synth

    moderator = Moderator(openai=fake_openai)
    result = await moderator.run(
        asset="US500",
        news_items=[("Fed cuts", "snippet", "BUY", Decimal("0.7"))],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )

    assert isinstance(result, ConsiliumResult)
    assert result.synthesis is synth
    assert len(result.turns) == 1
    assert len(result.verdicts) == 1

    turn = result.turns[0]
    assert turn.turn_idx == 0
    assert turn.agent == GPT_AGENT
    assert turn.role == "assistant"
    # Content is the assistant's serialized JSON output, ready for transcript display.
    assert json.loads(turn.content) == synth.raw_response
    assert turn.model == synth.model
    assert turn.cost_usd == synth.cost_usd
    assert turn.raw_response == synth.raw_response

    verdict = result.verdicts[0]
    assert verdict.agent == GPT_AGENT
    assert verdict.direction == "BUY"
    assert verdict.confidence == Decimal("0.78")
    assert verdict.rationale == "macro tailwind for US500"
    assert verdict.has_veto is False


async def test_run_flags_degraded_with_reason_single_agent_scaffold() -> None:
    """While only one analyst participates, every run is degraded — the
    aggregation rule needs >=2 analysts to be meaningful (slice 04)."""
    fake_openai = AsyncMock()
    fake_openai.synthesize.return_value = _synth()
    moderator = Moderator(openai=fake_openai)

    result = await moderator.run(
        asset="US500",
        news_items=[("Fed cuts", "snippet", "BUY", Decimal("0.7"))],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )

    assert result.degraded is True
    assert result.degraded_reason == "single_agent_scaffold"


async def test_run_propagates_none_synthesis_as_none() -> None:
    """If the underlying analyst returns None (fail-closed), the moderator
    returns None — the caller surfaces it as Outcome.fail(synth_unavailable),
    matching the pre-consilium behaviour."""
    fake_openai = AsyncMock()
    fake_openai.synthesize.return_value = None
    moderator = Moderator(openai=fake_openai)

    result = await moderator.run(
        asset="US500",
        news_items=[],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )

    assert result is None


async def test_run_emits_none_direction_verdict_when_synthesis_is_none() -> None:
    """Direction NONE from the analyst still produces a turn + verdict — both
    are persisted so the transcript records the abstention."""
    synth = _synth(direction="NONE", confidence=None, rationale=None)
    fake_openai = AsyncMock()
    fake_openai.synthesize.return_value = synth
    moderator = Moderator(openai=fake_openai)

    result = await moderator.run(
        asset="US500",
        news_items=[],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )

    assert result is not None
    assert len(result.turns) == 1
    assert len(result.verdicts) == 1
    assert result.verdicts[0].direction is None
    assert result.verdicts[0].confidence is None


async def test_run_calls_underlying_synthesize_exactly_once() -> None:
    fake_openai = AsyncMock()
    fake_openai.synthesize.return_value = _synth()
    moderator = Moderator(openai=fake_openai)

    await moderator.run(
        asset="US500",
        news_items=[],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )

    assert fake_openai.synthesize.await_count == 1


@pytest.mark.parametrize(
    ("hard_cap_override",),
    [(0,), (-1,)],
)
async def test_run_raises_when_hard_cap_is_non_positive(
    hard_cap_override: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The hard cap protects against an infinite loop; a misconfigured cap
    must fail fast, not silently degrade to zero turns."""
    monkeypatch.setattr(
        "src.analysis.consilium.moderator.HARD_CAP_TURNS", hard_cap_override
    )
    fake_openai = AsyncMock()
    moderator = Moderator(openai=fake_openai)

    with pytest.raises(ValueError, match="hard cap"):
        await moderator.run(
            asset="US500",
            news_items=[],
            quote=AsyncMock(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
