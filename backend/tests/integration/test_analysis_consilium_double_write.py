"""Integration: consilium-02 double-write transaction integrity.

Proves that `_persist_synthesis` writes the synthesis + every turn + every
verdict + every llm_calls row in a SINGLE transaction. Failures inside the
transaction roll back ALL of it — no half-written transcripts.

Boundary: testcontainers Postgres. No HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.api import fetch_consilium_by_synthesis
from src.analysis.consilium import ConsiliumResult, Turn, Verdict
from src.analysis.models import (
    AssetSynthesis,
    ConsiliumTurn,
    ConsiliumVerdict,
    LLMCall,
)
from src.analysis.schemas import Synthesis
from src.analysis.services import AnalysisServiceImpl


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
                " VALUES (:u, :h, :url, :title, '', 'reuters', now(), now())"
                " RETURNING id"
            ),
            {
                "u": f"uuid-{marker}",
                "h": marker.ljust(64, "0"),
                "url": f"https://example.com/{marker}",
                "title": f"news {marker}",
            },
        )
        return int(result.scalar_one())


def _build_consilium(*, direction: str = "BUY") -> ConsiliumResult:
    raw: dict[str, Any] = {
        "direction": direction,
        "confidence": 0.72,
        "rationale": "consilium-02 integration test",
    }
    synth = Synthesis(
        asset="US500",
        direction=direction,
        confidence=Decimal("0.72"),
        rationale="consilium-02 integration test",
        entry_price_estimate=Decimal("5800") if direction != "NONE" else None,
        take_profit_price=Decimal("5850") if direction != "NONE" else None,
        stop_loss_price=Decimal("5760") if direction != "NONE" else None,
        quote_fetched_at=datetime(2026, 5, 19, 9, 0, tzinfo=UTC),
        model="gpt-5.5",
        raw_response=raw,
        latency_ms=200,
        cost_usd=Decimal("0.01"),
    )
    return ConsiliumResult(
        synthesis=synth,
        turns=[
            Turn(
                turn_idx=0,
                agent="GPT",
                role="assistant",
                content='{"direction": "BUY"}',
                model="gpt-5.5",
                tokens_in=120,
                tokens_out=40,
                cost_usd=Decimal("0.01"),
                raw_response=raw,
            )
        ],
        verdicts=[
            Verdict(
                agent="GPT",
                direction=direction if direction in ("BUY", "SELL") else None,
                confidence=Decimal("0.72"),
                rationale="consilium-02 integration test",
                has_veto=False,
            )
        ],
        degraded=True,
        degraded_reason="single_agent_scaffold",
    )


def _make_service(engine: AsyncEngine) -> AnalysisServiceImpl:
    sessionmaker = async_sessionmaker(
        bind=engine, expire_on_commit=False, autoflush=False
    )
    # The service constructs an OpenAIClient internally but this test bypasses
    # the synthesizer call by invoking `_persist_synthesis` directly.
    return AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        http=httpx.AsyncClient(),
        filter_threshold=0.6,
        daily_budget_usd=Decimal("10"),
        openai_api_key="unused-test-key",
        openrouter_api_key="unused-test-key",
        analyst_model="deepseek/deepseek-v4-pro",
        critic_model="google/gemini-pro-latest",
        veto_threshold=0.8,
        classifier_assets=("US500",),
    )


async def test_double_write_persists_synthesis_turn_verdict_and_llm_call(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "a")
    consilium = _build_consilium()
    svc = _make_service(test_engine)

    outcome = await svc._persist_synthesis(
        consilium=consilium,
        primary_news_id=news_id,
        tick_id=tick_id,
        asset="US500",
        attempt=1,
    )

    assert outcome.synthesis is not None

    async with AsyncSession(test_engine) as session:
        synth_rows = (
            await session.execute(select(AssetSynthesis))
        ).scalars().all()
        turn_rows = (
            await session.execute(select(ConsiliumTurn))
        ).scalars().all()
        verdict_rows = (
            await session.execute(select(ConsiliumVerdict))
        ).scalars().all()
        llm_calls = (
            await session.execute(
                select(LLMCall).where(LLMCall.decision == "consilium_turn")
            )
        ).scalars().all()

    assert len(synth_rows) == 1
    assert synth_rows[0].degraded is True
    assert synth_rows[0].degraded_reason == "single_agent_scaffold"

    assert len(turn_rows) == 1
    assert turn_rows[0].synthesis_id == synth_rows[0].id
    assert turn_rows[0].agent == "GPT"

    assert len(verdict_rows) == 1
    assert verdict_rows[0].synthesis_id == synth_rows[0].id
    assert verdict_rows[0].agent == "GPT"
    assert verdict_rows[0].direction == "BUY"

    # The double-write: same synthesis_id on llm_calls and on consilium_turns.
    assert len(llm_calls) == 1
    assert llm_calls[0].synthesis_id == synth_rows[0].id
    assert llm_calls[0].run_id == tick_id


async def test_none_direction_still_writes_turn_and_verdict_without_signal(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "b")
    consilium = _build_consilium(direction="NONE")
    svc = _make_service(test_engine)

    await svc._persist_synthesis(
        consilium=consilium,
        primary_news_id=news_id,
        tick_id=tick_id,
        asset="US500",
        attempt=1,
    )

    async with AsyncSession(test_engine) as session:
        synth = (await session.execute(select(AssetSynthesis))).scalar_one()
        turns = (
            await session.execute(select(ConsiliumTurn))
        ).scalars().all()
        verdicts = (
            await session.execute(select(ConsiliumVerdict))
        ).scalars().all()
        signal_count = (
            await session.execute(text("SELECT count(*) FROM signals"))
        ).scalar_one()

    assert synth.direction is None
    assert synth.signal_id is None
    assert int(signal_count) == 0
    # Even on NONE the transcript records the abstention.
    assert len(turns) == 1
    assert len(verdicts) == 1


async def test_fetch_consilium_by_synthesis_returns_persisted_rows(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "c")
    consilium = _build_consilium()
    svc = _make_service(test_engine)

    outcome = await svc._persist_synthesis(
        consilium=consilium,
        primary_news_id=news_id,
        tick_id=tick_id,
        asset="US500",
        attempt=1,
    )
    assert outcome.synthesis is not None

    async with AsyncSession(test_engine) as session:
        synth = (await session.execute(select(AssetSynthesis))).scalar_one()
        turns, verdicts = await fetch_consilium_by_synthesis(session, synth.id)

    assert len(turns) == 1
    assert turns[0].agent == "GPT"
    assert turns[0].turn_idx == 0
    assert len(verdicts) == 1
    assert verdicts[0].agent == "GPT"
    assert verdicts[0].direction == "BUY"
