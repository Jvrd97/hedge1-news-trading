"""Integration: run_synth_wave streams consilium turns into orchestrator
progress as the wave runs (consilium-07).

Exercises the full observer chain — run_synth_wave -> synthesize_for_asset ->
Moderator.run(on_turn/on_verdict) -> progress.consilium_*_recorded — with the
LLM adapters swapped for AsyncMocks and persistence stubbed, so no DB or HTTP
is touched. Asserts the live snapshot accrues turns tagged with the right
asset.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock

import pytest
from src.analysis.consilium.schemas import ChatReply, Turn, Verdict, VoteReply
from src.analysis.schemas import ClassifiedNewsItem, Outcome, SynthInputs
from src.analysis.services import AnalysisServiceImpl
from src.orchestrator import progress
from src.settings.repo import ConsiliumConfig, SeatConfig
from src.shared.dto.quote import Quote

pytestmark = pytest.mark.asyncio


def _chat() -> ChatReply:
    return ChatReply(
        content="my read on the tape",
        model="m",
        tokens_in=1,
        tokens_out=1,
        cost_usd=Decimal("0"),
        raw_response=None,
    )


def _vote(direction: str | None, *, with_prices: bool = False) -> VoteReply:
    return VoteReply(
        direction=direction,
        confidence=Decimal("0.8"),
        rationale="r",
        model="m",
        tokens_in=1,
        tokens_out=1,
        cost_usd=Decimal("0"),
        raw_response=None,
        entry_price_estimate=Decimal("100") if with_prices else None,
        take_profit_price=Decimal("110") if with_prices else None,
        stop_loss_price=Decimal("95") if with_prices else None,
    )


def _agent(vote: VoteReply, *, consensus: bool | None = None) -> AsyncMock:
    m = AsyncMock()
    m.chat.return_value = _chat()
    m.final_vote.return_value = vote
    if consensus is not None:
        m.check_consensus.return_value = consensus
    return m


def _svc() -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        sessionmaker=AsyncMock(),
        filter_threshold=0.5,
        daily_budget_usd=Decimal("10"),
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(
            coordinator=SeatConfig("sonnet"),
            analyst=SeatConfig("sonnet"),
            critic=SeatConfig("sonnet"),
            optimist=SeatConfig("sonnet"),
        ),
        veto_threshold=0.8,
        classifier_assets=("GOLD",),
    )


def _item() -> ClassifiedNewsItem:
    return ClassifiedNewsItem(
        news_id=1,
        title="t",
        snippet="s",
        direction="BUY",
        confidence=Decimal("0.7"),
        published_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
    )


async def test_run_synth_wave_streams_turns_into_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    progress.start()
    svc = _svc()
    # Swap the three consilium seats for deterministic mocks.
    # Built in order: coordinator, analyst, optimist, critic.
    seats = iter(
        [
            _agent(_vote("BUY", with_prices=True), consensus=True),
            _agent(_vote("BUY")),
            _agent(_vote("BUY")),
            _agent(_vote("SELL")),
        ]
    )
    monkeypatch.setattr(svc, "_seat", lambda _seat: next(seats))

    # Stub persistence: the live stream is independent of the final DB write.
    async def _ok(**_: Any) -> Outcome:
        return Outcome.ok()

    monkeypatch.setattr(svc, "_persist_synthesis", _ok)

    async def _prepare(_asset: str) -> SynthInputs:
        return SynthInputs(
            quote=Quote(
                bid=Decimal("100"),
                ask=Decimal("101"),
                fetched_at=datetime(2026, 5, 20, 12, 0, tzinfo=UTC),
            ),
            bars=[],
            rsi=None,
            sma=None,
        )

    def _on_turn(asset: str, turn: Turn) -> None:
        progress.consilium_turn_recorded(
            asset,
            turn_idx=turn.turn_idx,
            agent=turn.agent,
            role=turn.role,
            content=turn.content,
            model=turn.model,
        )

    def _on_verdict(asset: str, verdict: Verdict) -> None:
        progress.consilium_verdict_recorded(
            asset,
            agent=verdict.agent,
            direction=verdict.direction,
            confidence=None,
            has_veto=verdict.has_veto,
        )

    await svc.run_synth_wave(
        tick_id=1,
        classifications_by_asset={"GOLD": [_item()]},
        prepare_inputs=_prepare,
        on_turn=_on_turn,
        on_verdict=_on_verdict,
    )

    snap = progress.snapshot()
    assert snap["consilium_turns"], "expected live turns in snapshot"
    assert all(t["asset"] == "GOLD" for t in snap["consilium_turns"])
    assert {t["agent"] for t in snap["consilium_turns"]} == {
        "COORDINATOR",
        "ANALYST",
        "OPTIMIST",
        "CRITIC",
    }
    assert {v["agent"] for v in snap["consilium_verdicts"]} == {
        "COORDINATOR",
        "ANALYST",
        "OPTIMIST",
        "CRITIC",
    }
