"""Consilium moderator (consilium-02 scaffold).

Round-robin chat loop across analysts. Slice 02 ships a degenerate single
agent (GPT only) — the analyst list has one entry, so "round-robin" produces
exactly one turn per run. The loop, hard cap, and ConsiliumResult shape are
in place so slices 03/04 can plug in Anthropic + Gemini without touching the
persistence layer.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Protocol

from src.analysis.consilium.schemas import ConsiliumResult, Turn, Verdict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from decimal import Decimal

    from src.analysis.api import CostTracker
    from src.analysis.schemas import Synthesis
    from src.prices.schemas import Candle
    from src.shared.dto.quote import Quote


# Maximum number of LLM exchanges the moderator will emit in one run, across
# all analysts. A guardrail against runaway loops — single-agent scaffold
# only ever emits 1 turn, but slice 04 will introduce branching.
HARD_CAP_TURNS: int = 25

# Stable agent identifiers — persisted in `consilium_turns.agent` and
# `consilium_verdicts.agent`. Adding analysts in later slices means appending
# to this list, never renaming an existing entry.
GPT_AGENT = "GPT"


class _SupportsSynthesize(Protocol):
    """Structural type for the synthesizer adapter consumed by the moderator.

    Matches `src.analysis.adapters.openai.OpenAIClient.synthesize` so the
    moderator can be unit-tested with a plain AsyncMock without dragging in
    the OpenAI client's full HTTP plumbing.
    """

    async def synthesize(
        self,
        *,
        asset: str,
        news_items: list[tuple[str, str, str, Decimal]],
        quote: Quote,
        bars: list[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
        cost_tracker: CostTracker | None = None,
    ) -> Synthesis | None: ...


class Moderator:
    """Drives the consilium turn-loop and emits a ConsiliumResult.

    In the single-agent scaffold the moderator delegates to the existing
    synthesizer adapter; the response becomes turn 0 and the only verdict.
    Once additional analysts join (slices 03/04), the loop will rotate
    through them while keeping the persistence contract unchanged.
    """

    def __init__(self, *, openai: _SupportsSynthesize) -> None:
        self._openai = openai

    async def run(
        self,
        *,
        asset: str,
        news_items: list[tuple[str, str, str, Decimal]],
        quote: Quote,
        bars: Sequence[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
        cost_tracker: CostTracker | None,
    ) -> ConsiliumResult | None:
        # Read via sys.modules so monkeypatch on the constant is honoured
        # without re-importing the moderator module itself.
        import sys  # noqa: PLC0415 (deferred import: must observe live patch)

        hard_cap = sys.modules[__name__].HARD_CAP_TURNS
        if hard_cap <= 0:
            raise ValueError(
                f"consilium hard cap must be positive, got {hard_cap}"
            )

        synth = await self._openai.synthesize(
            asset=asset,
            news_items=news_items,
            quote=quote,
            bars=list(bars),
            rsi=rsi,
            sma=sma,
            cost_tracker=cost_tracker,
        )
        if synth is None:
            return None

        turn = Turn(
            turn_idx=0,
            agent=GPT_AGENT,
            role="assistant",
            content=json.dumps(synth.raw_response, sort_keys=True),
            model=synth.model,
            tokens_in=None,
            tokens_out=None,
            cost_usd=synth.cost_usd,
            raw_response=synth.raw_response,
        )
        verdict = Verdict(
            agent=GPT_AGENT,
            direction=synth.direction if synth.direction in ("BUY", "SELL") else None,
            confidence=synth.confidence,
            rationale=synth.rationale,
            has_veto=False,
        )
        return ConsiliumResult(
            synthesis=synth,
            turns=[turn],
            verdicts=[verdict],
            degraded=True,
            degraded_reason="single_agent_scaffold",
        )
