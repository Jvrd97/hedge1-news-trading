"""Integration: a full 3-agent consilium synthesize_for_asset run.

Patches the service's three adapter clients with AsyncMocks returning
deterministic ChatReply / VoteReply values, runs `synthesize_for_asset`, and
asserts the DB end-state: one asset_synthesis row with the aggregated
direction, three consilium_verdicts rows, consilium_turns recorded, and a
matching signal when the majority is directional.

Boundary: testcontainers Postgres. No HTTP (adapters mocked).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.consilium import ANALYST_AGENT, COORDINATOR_AGENT, CRITIC_AGENT
from src.analysis.consilium.schemas import ChatReply, VoteReply
from src.analysis.models import AssetSynthesis, ConsiliumVerdict, Signal
from src.analysis.schemas import ClassifiedNewsItem
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig
from src.shared.dto.quote import Quote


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
        cost_usd=Decimal("0.001"),
        raw_response={"text": "..."},
    )


def _vote(direction: str | None, confidence: float, *, prices: bool) -> VoteReply:
    return VoteReply(
        direction=direction,
        confidence=Decimal(str(confidence)),
        rationale="r",
        model="m",
        tokens_in=10,
        tokens_out=5,
        cost_usd=Decimal("0.001"),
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


def _make_service(engine: AsyncEngine) -> AnalysisServiceImpl:
    sessionmaker = async_sessionmaker(
        bind=engine, expire_on_commit=False, autoflush=False
    )
    return AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        http=httpx.AsyncClient(),
        filter_threshold=0.6,
        daily_budget_usd=Decimal("10"),
        openai_api_key="unused",
        openrouter_api_key="unused",
        consilium_provider="openrouter",
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(
            coordinator=SeatConfig("deepseek/deepseek-v4-pro"),
            analyst=SeatConfig("deepseek/deepseek-v4-pro"),
            critic=SeatConfig("deepseek/deepseek-v4-pro"),
            optimist=SeatConfig("deepseek/deepseek-v4-pro"),
        ),
        veto_threshold=0.8,
        classifier_assets=("US500",),
    )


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
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "a")
    svc = _make_service(test_engine)
    svc._coordinator = _client(_vote("BUY", 0.9, prices=True), coordinator=True)
    svc._analyst = _client(_vote("BUY", 0.7, prices=False))
    svc._critic = _client(_vote("SELL", 0.5, prices=False))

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
        verdicts = (
            await session.execute(select(ConsiliumVerdict))
        ).scalars().all()
        signals = (await session.execute(select(Signal))).scalars().all()

    assert synth.direction == "BUY"
    assert synth.confidence == Decimal("0.8000")  # mean(0.9, 0.7)
    assert {v.agent for v in verdicts} == {
        COORDINATOR_AGENT,
        ANALYST_AGENT,
        CRITIC_AGENT,
    }
    assert len(signals) == 1
    assert signals[0].direction == "BUY"


async def test_gemini_veto_persists_none_and_no_signal(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "b")
    svc = _make_service(test_engine)
    svc._coordinator = _client(_vote("BUY", 0.9, prices=True), coordinator=True)
    svc._analyst = _client(_vote("BUY", 0.85, prices=False))
    svc._critic = _client(_vote(None, 0.9, prices=False))  # NONE >= threshold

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
        verdicts = (
            await session.execute(select(ConsiliumVerdict))
        ).scalars().all()
        signal_count = (
            await session.execute(text("SELECT count(*) FROM signals"))
        ).scalar_one()

    assert synth.direction is None
    assert int(signal_count) == 0
    gemini = next(v for v in verdicts if v.agent == CRITIC_AGENT)
    assert gemini.has_veto is True
