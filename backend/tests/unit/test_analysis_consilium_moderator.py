"""Unit: consilium.Moderator — single-pass round-robin (consilium-03).

Verifies the moderator visits each analyst in order, emits one turn per
analyst, dedupes verdicts to the last response per agent, and selects the
first non-None analyst's reply as the canonical Synthesis driving
`asset_synthesis`. Also pins the hard-cap guardrail.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from src.analysis.consilium import (
    DEEPSEEK_AGENT,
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
    model: str = "gpt-5.5",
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
        model=model,
        raw_response=raw_response,
        latency_ms=420,
        cost_usd=Decimal("0.0123"),
    )


async def _run(moderator: Moderator) -> ConsiliumResult | None:
    return await moderator.run(
        asset="US500",
        news_items=[("Fed cuts", "snippet", "BUY", Decimal("0.7"))],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )


def test_hard_cap_is_twenty_five_total_turns() -> None:
    assert HARD_CAP_TURNS == 25


async def test_single_agent_run_returns_one_turn_and_one_verdict() -> None:
    synth = _synth()
    gpt = AsyncMock()
    gpt.synthesize.return_value = synth
    moderator = Moderator(analysts=[(GPT_AGENT, gpt)])

    result = await _run(moderator)

    assert isinstance(result, ConsiliumResult)
    assert result.synthesis is synth
    assert len(result.turns) == 1
    assert result.turns[0].agent == GPT_AGENT
    assert result.turns[0].turn_idx == 0
    assert json.loads(result.turns[0].content) == synth.raw_response
    assert len(result.verdicts) == 1
    assert result.verdicts[0].agent == GPT_AGENT
    assert result.verdicts[0].direction == "BUY"
    assert result.degraded is True
    assert result.degraded_reason == "single_analyst"


async def test_two_analyst_round_robin_emits_turn_per_analyst_in_order() -> None:
    gpt_synth = _synth(direction="BUY", model="gpt-5.5")
    deepseek_synth = _synth(direction="SELL", model="deepseek/deepseek-v4-pro")
    gpt = AsyncMock()
    gpt.synthesize.return_value = gpt_synth
    deepseek = AsyncMock()
    deepseek.synthesize.return_value = deepseek_synth

    moderator = Moderator(
        analysts=[(GPT_AGENT, gpt), (DEEPSEEK_AGENT, deepseek)]
    )
    result = await _run(moderator)

    assert result is not None
    assert [t.agent for t in result.turns] == [GPT_AGENT, DEEPSEEK_AGENT]
    assert [t.turn_idx for t in result.turns] == [0, 1]
    assert result.turns[0].model == "gpt-5.5"
    assert result.turns[1].model == "deepseek/deepseek-v4-pro"
    # Primary synthesis is the FIRST analyst's reply (GPT by convention).
    assert result.synthesis is gpt_synth
    # Both verdicts present; agents distinct.
    assert {v.agent for v in result.verdicts} == {GPT_AGENT, DEEPSEEK_AGENT}
    # Without an aggregation rule, the run is still flagged degraded.
    assert result.degraded is True
    assert result.degraded_reason == "scaffold_no_aggregation_rule"


async def test_deepseek_failure_records_only_gpt_turn_and_flags_unavailable() -> None:
    gpt = AsyncMock()
    gpt.synthesize.return_value = _synth(model="gpt-5.5")
    deepseek = AsyncMock()
    deepseek.synthesize.return_value = None

    moderator = Moderator(
        analysts=[(GPT_AGENT, gpt), (DEEPSEEK_AGENT, deepseek)]
    )
    result = await _run(moderator)

    assert result is not None
    assert len(result.turns) == 1
    assert result.turns[0].agent == GPT_AGENT
    assert {v.agent for v in result.verdicts} == {GPT_AGENT}
    assert result.degraded_reason == f"analyst_unavailable:{DEEPSEEK_AGENT}"


async def test_gpt_failure_promotes_deepseek_to_primary_synthesis() -> None:
    """When the first-listed analyst fails closed, the next one's reply
    drives `asset_synthesis` — the canonical synthesis is the first
    successful response, not always the first-listed analyst."""
    gpt = AsyncMock()
    gpt.synthesize.return_value = None
    deepseek_synth = _synth(direction="SELL", model="deepseek/deepseek-v4-pro")
    deepseek = AsyncMock()
    deepseek.synthesize.return_value = deepseek_synth

    moderator = Moderator(
        analysts=[(GPT_AGENT, gpt), (DEEPSEEK_AGENT, deepseek)]
    )
    result = await _run(moderator)

    assert result is not None
    assert result.synthesis is deepseek_synth
    assert {v.agent for v in result.verdicts} == {DEEPSEEK_AGENT}
    assert result.degraded_reason == f"analyst_unavailable:{GPT_AGENT}"


async def test_all_analysts_failing_returns_none() -> None:
    gpt = AsyncMock()
    gpt.synthesize.return_value = None
    deepseek = AsyncMock()
    deepseek.synthesize.return_value = None
    moderator = Moderator(
        analysts=[(GPT_AGENT, gpt), (DEEPSEEK_AGENT, deepseek)]
    )
    assert await _run(moderator) is None


async def test_run_emits_none_direction_verdict_when_synthesis_is_none() -> None:
    synth = _synth(direction="NONE", confidence=None, rationale=None)
    gpt = AsyncMock()
    gpt.synthesize.return_value = synth
    moderator = Moderator(analysts=[(GPT_AGENT, gpt)])

    result = await _run(moderator)

    assert result is not None
    assert len(result.turns) == 1
    assert result.verdicts[0].direction is None


@pytest.mark.parametrize("hard_cap_override", [0, -1])
async def test_run_raises_when_hard_cap_is_non_positive(
    hard_cap_override: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "src.analysis.consilium.moderator.HARD_CAP_TURNS", hard_cap_override
    )
    gpt = AsyncMock()
    moderator = Moderator(analysts=[(GPT_AGENT, gpt)])
    with pytest.raises(ValueError, match="hard cap"):
        await _run(moderator)


async def test_constructor_rejects_empty_analyst_list() -> None:
    with pytest.raises(ValueError, match="at least one analyst"):
        Moderator(analysts=[])
