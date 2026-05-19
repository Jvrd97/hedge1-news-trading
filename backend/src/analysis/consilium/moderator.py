"""Consilium moderator (consilium-03: round-robin GPT + DeepSeek).

Iterates the configured analysts in order; each analyst gets one turn per
round and emits a Synthesis-shaped verdict. Slice 03 keeps the chat to a
single fixed-length round (one turn per analyst) — slice 04 will add
structured-vote rounds + an aggregation rule.

The aggregated `synthesis` passed downstream is the FIRST analyst's reply
(by convention, GPT). The other analysts' replies are persisted as turns
and verdicts so the transcript captures every voice, but they do not drive
`asset_synthesis` directly yet.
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
# all analysts. Guardrail against runaway loops; slice 03 emits at most
# `len(analysts) * CONSILIUM_ROUNDS` turns.
HARD_CAP_TURNS: int = 25

# Stable agent identifiers — persisted in `consilium_turns.agent` and
# `consilium_verdicts.agent`. Adding analysts in later slices means
# appending to this list, never renaming an existing entry.
GPT_AGENT = "GPT"
DEEPSEEK_AGENT = "DEEPSEEK"

# Fixed chat length for slice 03 — one turn per analyst, no early-stop.
CONSILIUM_ROUNDS: int = 1


class _SupportsSynthesize(Protocol):
    """Structural type for the synthesizer adapter consumed by the moderator.

    Matches the kw-only signature shared by `OpenAIClient.synthesize` and
    `OpenRouterClient.synthesize`, letting the moderator be unit-tested with
    a plain AsyncMock without dragging in HTTP plumbing.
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

    Analysts are supplied as an ordered list of `(agent_id, client)` tuples;
    the moderator visits them round-robin for `CONSILIUM_ROUNDS` rounds.
    Per-agent verdicts deduplicate to the agent's LAST turn (still N=1 per
    agent in slice 03 — relevant once slice 04 introduces multi-round
    structured-vote chats).
    """

    def __init__(
        self,
        *,
        analysts: Sequence[tuple[str, _SupportsSynthesize]],
    ) -> None:
        if not analysts:
            raise ValueError("Moderator requires at least one analyst")
        self._analysts = list(analysts)

    async def run(  # noqa: PLR0912 (linear round-robin + verdict aggregation)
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

        rounds = sys.modules[__name__].CONSILIUM_ROUNDS
        if rounds <= 0:
            raise ValueError(f"consilium rounds must be positive, got {rounds}")

        bars_list = list(bars)
        turns: list[Turn] = []
        # agent -> last successful Synthesis from that agent. Verdicts are
        # built from this map at the end so a later-round response naturally
        # overrides an earlier one once slice 04 introduces multi-round chats.
        last_per_agent: dict[str, Synthesis] = {}
        primary_synthesis: Synthesis | None = None

        turn_idx = 0
        for _ in range(rounds):
            for agent_id, analyst in self._analysts:
                if turn_idx >= hard_cap:
                    break
                synth = await analyst.synthesize(
                    asset=asset,
                    news_items=news_items,
                    quote=quote,
                    bars=bars_list,
                    rsi=rsi,
                    sma=sma,
                    cost_tracker=cost_tracker,
                )
                if synth is None:
                    # An analyst that fails closed records no turn — its
                    # absence is captured in the degraded reason below.
                    continue

                turns.append(
                    Turn(
                        turn_idx=turn_idx,
                        agent=agent_id,
                        role="assistant",
                        content=json.dumps(synth.raw_response, sort_keys=True),
                        model=synth.model,
                        tokens_in=None,
                        tokens_out=None,
                        cost_usd=synth.cost_usd,
                        raw_response=synth.raw_response,
                    )
                )
                last_per_agent[agent_id] = synth
                # The first non-None analyst result wires asset_synthesis.
                if primary_synthesis is None:
                    primary_synthesis = synth
                turn_idx += 1
            if turn_idx >= hard_cap:
                break

        if primary_synthesis is None:
            # Every analyst failed closed — nothing to persist.
            return None

        verdicts: list[Verdict] = []
        for agent_id, _ in self._analysts:
            synth = last_per_agent.get(agent_id)
            if synth is None:
                continue
            verdicts.append(
                Verdict(
                    agent=agent_id,
                    direction=(
                        synth.direction
                        if synth.direction in ("BUY", "SELL")
                        else None
                    ),
                    confidence=synth.confidence,
                    rationale=synth.rationale,
                    has_veto=False,
                )
            )

        # Slice 03 has no aggregation rule — runs remain degraded by design
        # until slice 04 lands a real vote-merging policy. The reason narrows
        # when only one analyst is configured or one of several failed closed.
        if len(self._analysts) < 2:
            degraded_reason = "single_analyst"
        elif len(verdicts) < len(self._analysts):
            missing = [
                agent_id
                for agent_id, _ in self._analysts
                if agent_id not in {v.agent for v in verdicts}
            ]
            degraded_reason = f"analyst_unavailable:{','.join(missing)}"
        else:
            degraded_reason = "scaffold_no_aggregation_rule"

        return ConsiliumResult(
            synthesis=primary_synthesis,
            turns=turns,
            verdicts=verdicts,
            degraded=True,
            degraded_reason=degraded_reason,
        )
