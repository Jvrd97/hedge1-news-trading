"""Unit: consilium.Moderator — 3-agent chat loop + early-stop + vote round.

The moderator runs a free-form round-robin (coordinator GPT → analyst DeepSeek
→ critic Gemini), enforces min/max turns per agent, lets the coordinator
early-stop once the floor is met, then collects one structured vote per agent
and aggregates them. All adapters are AsyncMocks returning deterministic
ChatReply / VoteReply values, so this suite never touches HTTP.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from src.analysis.consilium import (
    ANALYST_AGENT,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
    MIN_TURNS_PER_AGENT,
    Moderator,
)
from src.analysis.consilium.schemas import ChatReply, Turn, Verdict, VoteReply
from src.analysis.schemas import PackItem


def _pack_item() -> PackItem:
    return PackItem(
        title="Fed cuts",
        body="snippet",
        direction="BUY",
        confidence=Decimal("0.7"),
    )


def _chat(content: str = "...") -> ChatReply:
    return ChatReply(
        content=content,
        model="m",
        tokens_in=10,
        tokens_out=5,
        cost_usd=Decimal("0.001"),
        raw_response={"text": content},
    )


def _vote(
    direction: str | None,
    confidence: float,
    *,
    with_prices: bool = False,
) -> VoteReply:
    return VoteReply(
        direction=direction,
        confidence=Decimal(str(confidence)),
        rationale="r",
        model="m",
        tokens_in=10,
        tokens_out=5,
        cost_usd=Decimal("0.001"),
        raw_response={"direction": direction},
        entry_price_estimate=Decimal("5800") if with_prices else None,
        take_profit_price=Decimal("5850") if with_prices else None,
        stop_loss_price=Decimal("5760") if with_prices else None,
    )


def _agent(*, vote: VoteReply, consensus: bool | None = None) -> AsyncMock:
    m = AsyncMock()
    m.chat.return_value = _chat()
    m.final_vote.return_value = vote
    if consensus is not None:
        m.check_consensus.return_value = consensus
    return m


def _moderator(coordinator: AsyncMock, deepseek: AsyncMock, gemini: AsyncMock) -> Moderator:
    return Moderator(
        coordinator=(COORDINATOR_AGENT, "coordinator", coordinator),
        analysts=[
            (ANALYST_AGENT, "analyst", deepseek),
            (CRITIC_AGENT, "critic", gemini),
        ],
        critic_agent=CRITIC_AGENT,
        veto_threshold=0.8,
    )


async def _run(mod: Moderator):
    return await mod.run(
        asset="US500",
        news_items=[_pack_item()],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
    )


async def test_on_turn_fires_once_per_turn_in_order() -> None:
    """on_turn is invoked exactly once per emitted chat turn, in turn order,
    receiving the same Turn objects that land in the result."""
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.7))
    gemini = _agent(vote=_vote("SELL", 0.6))

    seen_turns: list[Turn] = []
    seen_verdicts: list[Verdict] = []
    result = await _moderator(coordinator, deepseek, gemini).run(
        asset="US500",
        news_items=[_pack_item()],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
        on_turn=seen_turns.append,
        on_verdict=seen_verdicts.append,
    )

    assert result is not None
    assert seen_turns == result.turns
    assert [t.turn_idx for t in seen_turns] == list(range(len(seen_turns)))
    # One verdict streamed per agent that voted.
    assert {v.agent for v in seen_verdicts} == {v.agent for v in result.verdicts}


async def test_on_turn_exception_does_not_kill_run() -> None:
    """A throwing observer must be swallowed — the consilium completes and the
    result is unaffected."""
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.7))
    gemini = _agent(vote=_vote("SELL", 0.6))

    def _boom(_: object) -> None:
        raise RuntimeError("observer blew up")

    result = await _moderator(coordinator, deepseek, gemini).run(
        asset="US500",
        news_items=[_pack_item()],
        quote=AsyncMock(),
        bars=[],
        rsi=None,
        sma=None,
        cost_tracker=None,
        on_turn=_boom,
        on_verdict=_boom,
    )

    assert result is not None
    assert result.synthesis.direction == "BUY"
    assert len(result.turns) >= MIN_TURNS_PER_AGENT * 3


async def test_pass_counts_toward_the_floor_without_entering_the_transcript() -> None:
    """A seat with nothing to add says PASS.

    The pass must still advance that agent's floor counter — otherwise one
    quiet seat keeps the other two talking up to MAX_TURNS_PER_AGENT — but it
    must never become a Turn that the next prompt and the final vote carry.
    Run #11 spent two thirds of its turns on exactly this kind of filler.
    """
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    analyst = _agent(vote=_vote("BUY", 0.7))
    critic = _agent(vote=_vote("SELL", 0.6))
    critic.chat.return_value = _chat("PASS")

    result = await _run(_moderator(coordinator, analyst, critic))

    assert result is not None
    assert all(t.content != "PASS" for t in result.turns)
    assert CRITIC_AGENT not in {t.agent for t in result.turns}
    # The silent seat did not stall the loop: the floor was reached and the
    # coordinator's early-stop probe ran.
    assert critic.chat.await_count == MIN_TURNS_PER_AGENT
    assert coordinator.check_consensus.await_count >= 1


async def test_early_stop_respects_min_turns_then_stops() -> None:
    """The coordinator says 'stop' as early as allowed; the loop must still
    give every agent at least MIN_TURNS_PER_AGENT turns first."""
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.7))
    gemini = _agent(vote=_vote("SELL", 0.6))

    result = await _run(_moderator(coordinator, deepseek, gemini))

    assert result is not None
    # Each agent spoke at least the floor number of times.
    per_agent: dict[str, int] = {}
    for turn in result.turns:
        per_agent[turn.agent] = per_agent.get(turn.agent, 0) + 1
    for agent in (COORDINATOR_AGENT, ANALYST_AGENT, CRITIC_AGENT):
        assert per_agent[agent] >= MIN_TURNS_PER_AGENT
    # Consensus probe is only consulted after the floor, so it fired.
    assert coordinator.check_consensus.await_count >= 1


async def test_majority_buy_drives_synthesis_with_coordinator_prices() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.9, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.7))
    gemini = _agent(vote=_vote("SELL", 0.5))

    result = await _run(_moderator(coordinator, deepseek, gemini))

    assert result is not None
    assert result.synthesis.direction == "BUY"
    # Confidence = mean of the two BUY voters (0.9, 0.7).
    assert result.synthesis.confidence == Decimal("0.8")
    # Prices come from the coordinator's vote.
    assert result.synthesis.entry_price_estimate == Decimal("5800")
    assert {v.agent for v in result.verdicts} == {
        COORDINATOR_AGENT,
        ANALYST_AGENT,
        CRITIC_AGENT,
    }


async def test_gemini_veto_forces_none_and_marks_verdict() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.9, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.85))
    gemini = _agent(vote=_vote(None, 0.9))  # NONE at >= threshold

    result = await _run(_moderator(coordinator, deepseek, gemini))

    assert result is not None
    assert result.synthesis.direction == "NONE"
    gemini_verdict = next(v for v in result.verdicts if v.agent == CRITIC_AGENT)
    assert gemini_verdict.has_veto is True


async def test_scatter_returns_none_direction() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.6, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("SELL", 0.6))
    gemini = _agent(vote=_vote(None, 0.4))

    result = await _run(_moderator(coordinator, deepseek, gemini))

    assert result is not None
    assert result.synthesis.direction == "NONE"


async def test_failed_analyst_vote_degrades_run() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    deepseek = _agent(vote=_vote("BUY", 0.7))
    gemini = _agent(vote=_vote(None, 0.4))
    gemini.final_vote.return_value = None  # critic vote failed

    result = await _run(_moderator(coordinator, deepseek, gemini))

    assert result is not None
    assert result.degraded is True
    assert CRITIC_AGENT in (result.degraded_reason or "")
    assert {v.agent for v in result.verdicts} == {COORDINATOR_AGENT, ANALYST_AGENT}


async def test_all_chat_failing_returns_none() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.8, with_prices=True), consensus=True)
    coordinator.chat.return_value = None
    deepseek = _agent(vote=_vote("BUY", 0.7))
    deepseek.chat.return_value = None
    gemini = _agent(vote=_vote("SELL", 0.6))
    gemini.chat.return_value = None

    result = await _run(_moderator(coordinator, deepseek, gemini))
    assert result is None


async def test_constructor_rejects_unknown_critic() -> None:
    coordinator = _agent(vote=_vote("BUY", 0.8))
    deepseek = _agent(vote=_vote("BUY", 0.7))
    with pytest.raises(ValueError, match="critic"):
        Moderator(
            coordinator=(COORDINATOR_AGENT, "coordinator", coordinator),
            analysts=[(ANALYST_AGENT, "analyst", deepseek)],
            critic_agent="NONEXISTENT",
            veto_threshold=0.8,
        )
