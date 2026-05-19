"""Integration: prompt_text round-trips through the repo into the DTOs.

Covers the three tables the slice touches — `llm_calls`,
`news_classifications`, `asset_synthesis` — and proves:
  * a fresh write persists the verbatim prompt
  * fetch-back surfaces it through ChainClassification / SynthesisDetail /
    LLMCallWithNews
  * legacy rows (prompt_text NULL) come back as None, not a crash

Boundary: testcontainers Postgres. No HTTP.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis import repo
from src.analysis.models import AssetSynthesis, NewsClassification
from src.analysis.schemas import Period, Synthesis

_PROMPT = [
    {"role": "system", "content": "you are a classifier"},
    {"role": "user", "content": "Title: Fed cuts"},
]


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


def _synth(prompt_text: list[dict[str, str]] | None) -> Synthesis:
    return Synthesis(
        asset="US500",
        direction="BUY",
        confidence=Decimal("0.7"),
        rationale="r",
        entry_price_estimate=Decimal("5800"),
        take_profit_price=Decimal("5850"),
        stop_loss_price=Decimal("5760"),
        quote_fetched_at=datetime(2026, 5, 19, 9, 0, tzinfo=UTC),
        model="gpt-5.5",
        raw_response={"direction": "BUY"},
        latency_ms=100,
        cost_usd=Decimal("0.01"),
        prompt_text=prompt_text,
    )


async def test_classification_persists_and_returns_prompt_text(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "a")
    # llm_calls row is required for list_classifications_for_run_and_asset's join.
    async with AsyncSession(test_engine) as session:
        await repo.record_llm_call(
            session,
            news_id=news_id,
            model="gpt-4o-mini",
            decision="relevant",
            raw_response={"relevant": True},
            prompt_text=_PROMPT,
            run_id=tick_id,
        )
        await repo.insert_classification(
            session,
            news_id=news_id,
            asset="US500",
            direction="BUY",
            confidence=Decimal("0.8"),
            model="gpt-4o-mini",
            raw_response={"asset": "US500"},
            latency_ms=10,
            cost_usd=Decimal("0.001"),
            prompt_text=_PROMPT,
        )
        await session.commit()

        rows = await repo.list_classifications_for_run_and_asset(
            session, tick_id, "US500"
        )
        calls = await repo.list_calls_by_period(session, Period.ALL)

    assert len(rows) == 1
    assert rows[0].prompt_text == _PROMPT
    relevant_calls = [c for c in calls if c.decision == "relevant"]
    assert relevant_calls[0].prompt_text == _PROMPT


async def test_synthesis_persists_and_returns_prompt_text(
    test_engine: AsyncEngine,
) -> None:
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "b")
    async with AsyncSession(test_engine) as session:
        synthesis_id, _signal_id = await repo.persist_synthesis(
            session,
            tick_id=tick_id,
            synthesis=_synth(_PROMPT),
            primary_news_id=news_id,
        )
        await session.commit()

        detail = await repo.get_synthesis_detail(session, synthesis_id)

    assert detail is not None
    assert detail.prompt_text == _PROMPT


async def test_legacy_null_prompt_text_returns_none(
    test_engine: AsyncEngine,
) -> None:
    """Rows written without a prompt (legacy / fail-closed) come back as None."""
    tick_id = await _insert_run(test_engine)
    news_id = await _insert_news(test_engine, "c")
    async with AsyncSession(test_engine) as session:
        synthesis_id, _ = await repo.persist_synthesis(
            session,
            tick_id=tick_id,
            synthesis=_synth(None),
            primary_news_id=news_id,
        )
        await repo.insert_classification(
            session,
            news_id=news_id,
            asset="US500",
            direction="BUY",
            confidence=Decimal("0.8"),
            model="gpt-4o-mini",
            raw_response={"asset": "US500"},
            latency_ms=10,
            cost_usd=Decimal("0.001"),
            prompt_text=None,
        )
        await session.commit()

        detail = await repo.get_synthesis_detail(session, synthesis_id)
        synth_row = (
            await session.execute(select(AssetSynthesis))
        ).scalar_one()
        class_row = (
            await session.execute(select(NewsClassification))
        ).scalar_one()

    assert detail is not None
    assert detail.prompt_text is None
    assert synth_row.prompt_text is None
    assert class_row.prompt_text is None
