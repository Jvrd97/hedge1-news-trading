# [review:need-review] run11-11-source-and-date-in-pack
# summary: the seats' context names the publisher, the article date and the quote time
"""Consilium moderator (consilium-04: GPT coordinator + DeepSeek + Gemini).

Runs a free-form round-robin chat (coordinator → analyst → critic → ...),
enforces a per-agent turn floor/ceiling, lets the coordinator early-stop once
the floor is met, then forces one structured vote per agent and folds the
three verdicts through the deterministic aggregation rule.

The persisted `Synthesis` takes its direction from the aggregated majority,
its confidence from the mean of the agreeing verdicts, and its absolute
prices from the coordinator's (GPT) vote — the PRD keeps GPT as the TP/SL
source while deferring "who forms prices" to a later slice.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Protocol

from src.analysis.consilium.aggregator import aggregate
from src.analysis.consilium.schemas import (
    ChatReply,
    ConsiliumResult,
    Turn,
    Verdict,
    VoteReply,
)
from src.analysis.schemas import PackItem, Synthesis
from src.prices.format import format_ohlc

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from src.analysis.api import CostTracker
    from src.prices.schemas import Candle
    from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

# Maximum number of LLM exchanges the moderator will emit in one run, across
# all agents — a guardrail against runaway loops.
HARD_CAP_TURNS: int = 75

# Stable agent identifiers — persisted in `consilium_turns.agent` and
# `consilium_verdicts.agent`. These name the three *seats* (by role), not the
# underlying model: the actual model rides in each Turn/Verdict `model` field,
# so the same seat can be backed by any provider. Append new seats; never
# rename an existing one (it would orphan historical rows).
COORDINATOR_AGENT = "COORDINATOR"
ANALYST_AGENT = "ANALYST"
CRITIC_AGENT = "CRITIC"
OPTIMIST_AGENT = "OPTIMIST"

# Retained from consilium-03 for backward references; the 04 loop is bounded
# by the per-agent floor/ceiling below rather than a fixed round count.
CONSILIUM_ROUNDS: int = 1

# Free-form chat bounds per agent (consilium-04). The coordinator may only
# propose early-stop once every agent has spoken at least MIN_TURNS_PER_AGENT
# times; the loop hard-stops at MAX_TURNS_PER_AGENT regardless.
#
# The floor was 5, which forced 15 turns before the consensus probe was even
# called: run #11 spent two thirds of its turns on "Signed off" and "Ledger
# sealed" restating a verdict already reached, and every one of them was
# replayed into the final vote prompt.
MIN_TURNS_PER_AGENT: int = 2
MAX_TURNS_PER_AGENT: int = 25

_SYNTHESIS_MODEL = "consilium"

# Appended to every seat's system prompt: an agent with nothing new to add
# should say so in one token instead of ceremonially restating the verdict.
_PASS_TOKEN = "PASS"
_PASS_GUIDANCE = (
    " If the discussion has covered your points and you have nothing"
    f" substantively new to add, reply with exactly {_PASS_TOKEN} and nothing"
    " else. Never restate agreement you have already expressed."
)

_ROLE_GUIDANCE = {
    "coordinator": (
        "You are the coordinator of a trading consilium. Lead the discussion,"
        " weigh the analyst's structural read against the critic's red flags,"
        " and steer toward a decision."
    ),
    "analyst": (
        "You are the analyst in a trading consilium. Give a structural read of"
        " the macro / news / market context and argue a direction."
    ),
    "critic": (
        "You are the critic in a trading consilium. Hunt for red flags and"
        " counter-arguments; you may argue for NONE (no trade) when the case"
        " is weak."
    ),
    # The critic's mirror. Without it the only seat with an explicit licence to
    # take a position was the one arguing against taking one, and the table
    # abstained on every synthesis it produced across runs 19-24.
    "optimist": (
        "You are the optimist in a trading consilium. Build the strongest"
        " honest case FOR taking a position: name the asymmetry, the entry, the"
        " invalidation and what would have to be true. Answer the critic's red"
        " flags rather than repeating them. You are not a cheerleader — do not"
        " invent a catalyst, and say plainly when the case cannot be made. But"
        " an unproven case is not a refuted one, and 'wait for confirmation' is"
        " a position with a cost: name that cost."
    ),
}


class _ChatAgent(Protocol):
    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> ChatReply | None: ...

    async def final_vote(
        self,
        messages: list[dict[str, str]],
        *,
        with_prices: bool,
        cost_tracker: CostTracker | None = None,
    ) -> VoteReply | None: ...


class _Coordinator(_ChatAgent, Protocol):
    async def check_consensus(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> bool: ...


_Participant = tuple[str, str, _ChatAgent]


class Moderator:
    """Drives the consilium turn-loop and emits a ConsiliumResult."""

    def __init__(
        self,
        *,
        coordinator: tuple[str, str, _Coordinator],
        analysts: Sequence[_Participant],
        critic_agent: str,
        veto_threshold: float,
    ) -> None:
        self._coordinator_agent, self._coordinator_role, self._coordinator = (
            coordinator
        )
        self._analysts = list(analysts)
        self._critic_agent = critic_agent
        self._veto_threshold = veto_threshold
        agent_ids = {self._coordinator_agent} | {a for a, _, _ in self._analysts}
        if critic_agent not in agent_ids:
            raise ValueError(
                f"critic_agent {critic_agent!r} is not among the participants"
            )

    def _participants(self) -> list[_Participant]:
        return [
            (self._coordinator_agent, self._coordinator_role, self._coordinator),
            *self._analysts,
        ]

    async def _discuss(
        self,
        *,
        participants: list[_Participant],
        context: str,
        bounds: tuple[int, int, int],
        cost_tracker: CostTracker | None,
        on_turn: Callable[[Turn], None] | None,
    ) -> list[Turn]:
        """Free-form round-robin until the coordinator calls it, or a cap hits.

        Returns the transcript; an empty list means every adapter was down.
        """
        hard_cap, min_turns, max_turns = bounds
        turns: list[Turn] = []
        per_agent_count: dict[str, int] = {a: 0 for a, _, _ in participants}
        turn_idx = 0

        keep_going = True
        while keep_going:
            round_progress = 0
            for agent_id, role, client in participants:
                if turn_idx >= hard_cap or per_agent_count[agent_id] >= max_turns:
                    keep_going = False
                    break
                reply = await client.chat(
                    _chat_messages(role, context, turns),
                    cost_tracker=cost_tracker,
                )
                if reply is None:
                    continue
                per_agent_count[agent_id] += 1
                round_progress += 1
                if _is_pass(reply.content):
                    # A pass is progress, not silence: it counts toward the
                    # floor (otherwise one quiet seat would keep the other two
                    # talking up to MAX_TURNS_PER_AGENT) but never becomes a
                    # Turn the next prompt has to carry.
                    continue
                turn = Turn(
                    turn_idx=turn_idx,
                    agent=agent_id,
                    role=role,
                    content=reply.content,
                    model=reply.model,
                    tokens_in=reply.tokens_in,
                    tokens_out=reply.tokens_out,
                    cost_usd=reply.cost_usd,
                    raw_response=reply.raw_response,
                    prompt_text=reply.prompt_text,
                )
                turns.append(turn)
                _safe_notify(on_turn, turn)
                turn_idx += 1

            # A round where every agent failed to speak makes no progress —
            # bail rather than spin forever (all adapters down).
            if round_progress == 0:
                break

            # Early-stop only once everyone has cleared the floor.
            floor_met = all(c >= min_turns for c in per_agent_count.values())
            if (
                keep_going
                and floor_met
                and await self._coordinator.check_consensus(
                    _consensus_messages(self._coordinator_role, context, turns),
                    cost_tracker=cost_tracker,
                )
            ):
                keep_going = False
        return turns

    async def run(
        self,
        *,
        asset: str,
        news_items: list[PackItem],
        quote: Quote,
        bars: Sequence[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
        cost_tracker: CostTracker | None,
        asset_label: str | None = None,
        on_turn: Callable[[Turn], None] | None = None,
        on_verdict: Callable[[Verdict], None] | None = None,
    ) -> ConsiliumResult | None:
        import sys  # noqa: PLC0415 (deferred import: observe live monkeypatch)

        self_mod = sys.modules[__name__]
        hard_cap: int = self_mod.HARD_CAP_TURNS
        min_turns: int = self_mod.MIN_TURNS_PER_AGENT
        max_turns: int = self_mod.MAX_TURNS_PER_AGENT
        if hard_cap <= 0 or min_turns <= 0 or max_turns < min_turns:
            raise ValueError("consilium turn bounds are misconfigured")

        participants = self._participants()
        context = _render_context(
            asset, news_items, quote, rsi, sma, bars, asset_label=asset_label
        )
        started = time.perf_counter()

        turns = await self._discuss(
            participants=participants,
            context=context,
            bounds=(hard_cap, min_turns, max_turns),
            cost_tracker=cost_tracker,
            on_turn=on_turn,
        )
        if not turns:
            return None

        # Structured vote round: each agent votes on the full transcript.
        verdicts: list[Verdict] = []
        vote_cost = Decimal("0")
        coordinator_vote: VoteReply | None = None
        for agent_id, role, client in participants:
            vote = await client.final_vote(
                _vote_messages(role, context, turns),
                with_prices=(agent_id == self._coordinator_agent),
                cost_tracker=cost_tracker,
            )
            if vote is None:
                continue
            vote_cost += vote.cost_usd
            if agent_id == self._coordinator_agent:
                coordinator_vote = vote
            verdict = Verdict(
                agent=agent_id,
                direction=vote.direction,
                confidence=vote.confidence,
                rationale=vote.rationale,
                has_veto=False,
            )
            verdicts.append(verdict)
            _safe_notify(on_verdict, verdict)

        decision = aggregate(
            verdicts,
            critic_agent=self._critic_agent,
            veto_threshold=self._veto_threshold,
        )

        # Stamp the veto flag onto the critic's verdict so the persisted row
        # records which voice exercised it.
        if decision.has_veto:
            verdicts = [
                Verdict(
                    agent=v.agent,
                    direction=v.direction,
                    confidence=v.confidence,
                    rationale=v.rationale,
                    has_veto=(v.agent == self._critic_agent),
                )
                for v in verdicts
            ]

        total_cost = sum((t.cost_usd for t in turns), start=Decimal("0")) + vote_cost
        degraded, degraded_reason = self._degradation(verdicts)
        synthesis = self._build_synthesis(
            asset=asset,
            quote=quote,
            decision_direction=decision.direction,
            decision_confidence=decision.confidence,
            coordinator_vote=coordinator_vote,
            verdicts=verdicts,
            decision_reason=decision.reason,
            cost_usd=total_cost,
            # The whole deliberation, not one call: a six-minute consilium was
            # being recorded as 0 ms, which made "where did the time go"
            # unanswerable from the database (run11-18).
            latency_ms=int((time.perf_counter() - started) * 1000),
            prompt_text=_vote_messages(self._coordinator_role, context, turns),
        )
        return ConsiliumResult(
            synthesis=synthesis,
            turns=turns,
            verdicts=verdicts,
            degraded=degraded,
            degraded_reason=degraded_reason,
        )

    def _degradation(self, verdicts: list[Verdict]) -> tuple[bool, str | None]:
        expected = {self._coordinator_agent} | {a for a, _, _ in self._analysts}
        present = {v.agent for v in verdicts}
        missing = sorted(expected - present)
        if missing:
            return True, f"analyst_unavailable:{','.join(missing)}"
        return False, None

    def _build_synthesis(
        self,
        *,
        asset: str,
        quote: Quote,
        decision_direction: str | None,
        decision_confidence: Decimal | None,
        coordinator_vote: VoteReply | None,
        verdicts: list[Verdict],
        decision_reason: str,
        cost_usd: Decimal,
        latency_ms: int,
        prompt_text: list[dict[str, str]],
    ) -> Synthesis:
        direction = decision_direction or "NONE"
        # Prices only matter on a directional decision; pull them from the
        # coordinator's vote (the PRD's designated price source).
        if direction in ("BUY", "SELL") and coordinator_vote is not None:
            entry = coordinator_vote.entry_price_estimate
            tp = coordinator_vote.take_profit_price
            sl = coordinator_vote.stop_loss_price
            if entry is None or tp is None or sl is None:
                # No usable price levels — cannot open a position. The reason
                # tag has to follow: leaving it at "majority" recorded a
                # decision the consilium never took (run11-21).
                logger.warning(
                    "consilium %s: majority %s dropped to NONE — coordinator "
                    "returned no entry/TP/SL",
                    asset,
                    direction,
                )
                direction = "NONE"
                decision_reason = "prices_missing"
                entry = tp = sl = None
        else:
            entry = tp = sl = None
        rationale = (
            coordinator_vote.rationale if coordinator_vote is not None else None
        )
        return Synthesis(
            asset=asset,
            direction=direction,
            confidence=decision_confidence,
            rationale=rationale,
            entry_price_estimate=entry,
            take_profit_price=tp,
            stop_loss_price=sl,
            quote_fetched_at=quote.fetched_at,
            model=_SYNTHESIS_MODEL,
            raw_response={
                "decision": decision_reason,
                "direction": direction,
                "verdicts": [
                    {
                        "agent": v.agent,
                        "direction": v.direction,
                        "confidence": (
                            float(v.confidence) if v.confidence is not None else None
                        ),
                        "has_veto": v.has_veto,
                    }
                    for v in verdicts
                ],
            },
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            prompt_text=list(prompt_text),
        )


def _safe_notify[NotifyT](
    callback: Callable[[NotifyT], None] | None, payload: NotifyT
) -> None:
    """Fire a live-stream observer without letting it break the tick.

    Observers (e.g. the orchestrator's progress recorder) are best-effort UI
    affordances; a raising callback must never abort the consilium run.
    """
    if callback is None:
        return
    try:
        callback(payload)
    except Exception:
        logger.exception("consilium observer callback failed -- ignoring")


def _render_context(
    asset: str,
    news_items: list[PackItem],
    quote: Quote,
    rsi: Decimal | None,
    sma: Decimal | None,
    bars: Sequence[Candle] | None = None,
    asset_label: str | None = None,
) -> str:
    """Everything the seats see about one asset.

    `bars` defaults to None so the existing positional callers in the tests keep
    working; the live path always passes the window ADR-0024 asks for.

    `asset_label` is the epic plus the broker instrument name; the seats see it
    instead of a bare code they would otherwise have to guess at.
    """
    # `body` is the article text `analysis.services` already resolved and
    # capped (scraped `full_text`, else the Currents teaser). Each item is
    # rendered as its own block so a full body stays readable in the prompt,
    # with a provenance line above it: without the publisher and the filing
    # time a seat cannot weigh a wire report against a blog reprint, nor a
    # fresh story against a three-day-old one (run11-11).
    pack = "\n\n".join(
        f"- [{item.direction} {float(item.confidence):.2f}] {item.title}\n"
        f"  source: {item.source} | published: {item.published_label()}\n"
        f"  {item.body or '(no body)'}"
        for item in news_items
    ) or "(no news)"
    series = format_ohlc(list(bars)) if bars else "(no bars)"
    return (
        f"Asset: {asset_label or asset}\n"
        f"Quote: bid={quote.bid} ask={quote.ask}"
        f" fetched_at={quote.fetched_at.isoformat()}\n"
        f"RSI(14): {rsi if rsi is not None else 'n/a'}\n"
        f"SMA(20): {sma if sma is not None else 'n/a'}\n"
        f"Recent hourly bars (oldest first):\n{series}\n"
        f"Classified news pack:\n{pack}"
    )


def _transcript(turns: list[Turn]) -> str:
    if not turns:
        return "(discussion has not started)"
    return "\n".join(f"{t.agent}: {t.content}" for t in turns)


def _chat_messages(
    role: str, context: str, turns: list[Turn]
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _ROLE_GUIDANCE.get(role, "") + _PASS_GUIDANCE},
        {
            "role": "user",
            "content": (
                f"{context}\n\nDiscussion so far:\n{_transcript(turns)}\n\n"
                f"Add your next contribution as the {role}."
            ),
        },
    ]


def _is_pass(content: str) -> bool:
    """True when a seat declined to add anything this round."""
    return content.strip().strip(".*_`").upper() == _PASS_TOKEN


def _consensus_messages(
    role: str, context: str, turns: list[Turn]
) -> list[dict[str, str]]:
    """Ask the coordinator whether the discussion is finished.

    Kept separate from `_chat_messages`: reusing the "add your next
    contribution" prompt asked for a reply and then read a boolean out of it,
    and on the CLI transport the byte-identical prompt collapsed the session
    delta to nothing (see run11-15).
    """
    return [
        {"role": "system", "content": _ROLE_GUIDANCE.get(role, "")},
        {
            "role": "user",
            "content": (
                f"{context}\n\nDiscussion so far:\n{_transcript(turns)}\n\n"
                "Has the consilium reached a stable conclusion? Answer true"
                " only when further turns would add no new argument."
            ),
        },
    ]


def _vote_messages(
    role: str, context: str, turns: list[Turn]
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _ROLE_GUIDANCE.get(role, "")},
        {
            "role": "user",
            "content": (
                f"{context}\n\nFull discussion:\n{_transcript(turns)}\n\n"
                "Give your final structured verdict (direction, confidence,"
                " rationale). If you vote NONE, confidence is not how unsure you"
                " are — it is how disqualifying your objection is. Reserve 0.9+"
                " for a concrete fact that makes the trade wrong; a high NONE"
                " confidence cancels the signal even when the others agree."
            ),
        },
    ]
