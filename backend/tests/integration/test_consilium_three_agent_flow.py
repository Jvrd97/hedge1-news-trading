# [review:need-review] integ-tests-llm
# summary: full consilium run with AsyncMock seats injected through `_seat` (four seats:
#          coordinator, analyst, optimist, critic) — was patching removed attributes.
"""Integration: a full multi-seat consilium synthesize_for_asset run.

Replaces the seats `AnalysisServiceImpl._seat` would build on the Claude CLI
with AsyncMocks returning deterministic ChatReply / VoteReply values, runs
`synthesize_for_asset`, and asserts the DB end-state: one asset_synthesis row
with the aggregated direction, one consilium_verdicts row per seat,
consilium_turns recorded, and a matching signal when the majority is
directional.

Boundary: testcontainers Postgres. No CLI (seats mocked).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.consilium import (
    ANALYST_AGENT,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
    OPTIMIST_AGENT,
)
from src.analysis.consilium.schemas import ChatReply, VoteReply
from src.analysis.models import AssetSynthesis, ConsiliumTurn, ConsiliumVerdict, Signal
from src.analysis.schemas import ClassifiedNewsItem
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import SeatConfig
from src.shared.dto.quote import Quote

from tests.integration._claude_fakes import make_service


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def _clean(test_engine: AsyncEngine) -> AsyncIterator[None]:
    statements = (
        "DELETE FROM consilium_verdicts",
        "DELETE FROM consilium_turns",
        "DELETE FROM llm_calls",
        "DELETE FROM news_classifications",
        "DELETE FROM asset_synthesis",
        "DELETE FROM signals",
        "DELETE FROM news",
        "DELETE FROM orchestrator_runs",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


async def _insert_run(engine: AsyncEngine) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO orchestrator_runs (started_at, status)"
                " VALUES (now(), 'running') RETURNING id"
            )
        )
        return int(result.scalar_one())


async def _insert_news(engine: AsyncEngine, marker: str) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet, source,"
                "  published_at, fetched_at)"
                " VALUES (:u, :h, :url, 'news', '', 'reuters', now(), now())"
                " RETURNING id"
            ),
            {
                "u": f"uuid-{marker}",
                "h": marker.ljust(64, "0"),
                "url": f"https://example.com/{marker}",
            },
        )
        return int(result.scalar_one())


def _chat() -> ChatReply:
    return ChatReply(
        content="...",
        model="m",
        tokens_in=10,
        tokens_out=5,
        cost_usd=Decimal("0"),
        raw_response={"text": "..."},
    )


def _vote(direction: str | None, confidence: float, *, prices: bool = False) -> VoteReply:
    return VoteReply(
        direction=direction,
        confidence=Decimal(str(confidence)),
        rationale="r",
        model="m",
        tokens_in=10,
        tokens_out=5,
        cost_usd=Decimal("0"),
        raw_response={"direction": direction},
        entry_price_estimate=Decimal("5800") if prices else None,
        take_profit_price=Decimal("5850") if prices else None,
        stop_loss_price=Decimal("5760") if prices else None,
    )


def _client(vote: VoteReply, *, coordinator: bool = False) -> AsyncMock:
    m = AsyncMock()
    m.chat.return_value = _chat()
    m.final_vote.return_value = vote
    if coordinator:
        m.check_consensus.return_value = True
    return m


def _service_with_seats(
    engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    *,
    coordinator: VoteReply,
    analyst: VoteReply,
    optimist: VoteReply,
    critic: VoteReply,
) -> AnalysisServiceImpl:
    """Service whose `_seat` hands out mocks in the order synthesis builds
    seats: coordinator, analyst, optimist, critic."""
    svc = make_service(engine, classifier_assets=("US500",))
    seats = iter(
        [
            _client(coordinator, coordinator=True),
            _client(analyst),
            _client(optimist),
            _client(critic),
        ]
    )

    def seat(_config: SeatConfig) -> AsyncMock:
        return next(seats)

    monkeypatch.setattr(svc, "_seat", seat)
    return svc


def _quote() -> Quote:
    return Quote(
        bid=Decimal("5790"),
        ask=Decimal("5795"),
        fetched_at=datetime(2026, 5, 19, 9, 0, tzinfo=UTC),
    )


def _items(news_id: int) -> list[ClassifiedNewsItem]:
    return [
        ClassifiedNewsItem(
            news_id=news_id,
            title="Fed cuts",
            snippet="snippet",
            direction="BUY",
            confidence=Decimal("0.7"),
            published_at=datetime(2026, 5, 19, 8, 0, tzinfo=UTC),
        )
    ]


async def test_majority_buy_persists_synthesis_verdicts_and_signal(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "a")
    svc = _service_with_seats(
        test_engine,
        monkeypatch,
        coordinator=_vote("BUY", 0.9, prices=True),
        analyst=_vote("BUY", 0.7),
        optimist=_vote(None, 0.3),  # abstains: does not count toward the majority
        critic=_vote("SELL", 0.5),
    )

    outcome = await svc.synthesize_for_asset(
        tick_id=tick_id,
        asset="US500",
        classified_items=_items(news_id),
        quote=_quote(),
        bars=[],
        rsi=None,
        sma=None,
    )

    assert outcome.synthesis is not None
    async with AsyncSession(test_engine) as session:
        synth = (await session.execute(select(AssetSynthesis))).scalar_one()
        verdicts = (await session.execute(select(ConsiliumVerdict))).scalars().all()
        signals = (await session.execute(select(Signal))).scalars().all()
        turn_count = (
            await session.execute(select(func.count()).select_from(ConsiliumTurn))
        ).scalar_one()

    assert synth.direction == "BUY"
    assert synth.confidence == Decimal("0.8000")  # mean(0.9, 0.7)
    assert {v.agent for v in verdicts} == {
        COORDINATOR_AGENT,
        ANALYST_AGENT,
        OPTIMIST_AGENT,
        CRITIC_AGENT,
    }
    assert turn_count > 0
    assert len(signals) == 1
    assert signals[0].direction == "BUY"


async def test_critic_veto_persists_none_and_no_signal(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "b")
    svc = _service_with_seats(
        test_engine,
        monkeypatch,
        coordinator=_vote("BUY", 0.9, prices=True),
        analyst=_vote("BUY", 0.85),
        optimist=_vote("BUY", 0.8),
        critic=_vote(None, 0.9),  # NONE >= veto threshold
    )

    await svc.synthesize_for_asset(
        tick_id=tick_id,
        asset="US500",
        classified_items=_items(news_id),
        quote=_quote(),
        bars=[],
        rsi=None,
        sma=None,
    )

    async with AsyncSession(test_engine) as session:
        synth = (await session.execute(select(AssetSynthesis))).scalar_one()
        verdicts = (await session.execute(select(ConsiliumVerdict))).scalars().all()
        signal_count = (await session.execute(text("SELECT count(*) FROM signals"))).scalar_one()

    assert synth.direction is None
    assert int(signal_count) == 0
    critic = next(v for v in verdicts if v.agent == CRITIC_AGENT)
    assert critic.has_veto is True
    assert all(not v.has_veto for v in verdicts if v.agent != CRITIC_AGENT)
