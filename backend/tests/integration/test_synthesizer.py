"""Integration: stage-2 synthesizer fan-out (ADR-0024).

Boundary: testcontainers Postgres + respx-mocked OpenAI + an in-memory Quote.
The synthesizer reads classified news from an in-memory dict (orchestrator
hand-off), so we don't go through Phase 2 here — these tests pin the
synthesizer service contract in isolation.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest_asyncio
import respx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.models import AssetSynthesis, Signal
from src.analysis.schemas import ClassifiedNewsItem
from src.analysis.services import AnalysisServiceImpl
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


def _synth_payload(
    *,
    direction: str = "BUY",
    confidence: float = 0.72,
    entry: float = 5440.0,
    tp: float = 5500.0,
    sl: float = 5400.0,
    rationale: str = "Fed pause + strong earnings.",
) -> dict[str, object]:
    """gpt-5.5 chat-completion body carrying a stage-2 synthesis."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "direction": direction,
                            "confidence": confidence,
                            "entry_price_estimate": entry,
                            "take_profit_price": tp,
                            "stop_loss_price": sl,
                            "rationale": rationale,
                        }
                    ),
                }
            }
        ],
        "usage": {"prompt_tokens": 800, "completion_tokens": 120},
    }


# ── fixtures ────────────────────────────────────────────────────────────────


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncEngine:  # type: ignore[type-arg]
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM asset_synthesis",
        "DELETE FROM signals",
        "DELETE FROM news_classifications",
        "DELETE FROM llm_calls",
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


async def _seed_tick(engine: AsyncEngine) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO orchestrator_runs (started_at, status)"
                " VALUES (now(), 'running') RETURNING id"
            )
        )
        return int(result.scalar_one())


async def _seed_news(engine: AsyncEngine, *, news_id_hint: str) -> int:
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO news"
                " (uuid_from_elements, url_hash, url, title, snippet,"
                " source, published_at, fetched_at)"
                " VALUES (:h, :h, :url, :title, :snippet,"
                " 'reuters', now(), now()) RETURNING id"
            ),
            {
                "h": news_id_hint.ljust(64, "x")[:64],
                "url": f"https://example.com/{news_id_hint}",
                "title": f"title {news_id_hint}",
                "snippet": f"snippet {news_id_hint}",
            },
        )
        return int(result.scalar_one())


def _quote() -> Quote:
    return Quote(
        bid=Decimal("5440.0"),
        ask=Decimal("5441.0"),
        fetched_at=datetime(2026, 5, 16, 12, 0, tzinfo=UTC),
    )


def _bars(n: int = 24) -> list[Candle]:
    return [
        Candle(
            epic="US500",
            ts=datetime(2026, 5, 16, i, 0, tzinfo=UTC),
            resolution="HOUR",
            open=Decimal("5400") + Decimal(i),
            high=Decimal("5410") + Decimal(i),
            low=Decimal("5390") + Decimal(i),
            close=Decimal("5400") + Decimal(i),
            volume=None,
        )
        for i in range(n)
    ]


def _make_svc(engine: AsyncEngine, http: httpx.AsyncClient) -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        sessionmaker=async_sessionmaker(
            bind=engine, expire_on_commit=False, autoflush=False
        ),
        http=http,
        ollama_url="http://localhost:11434",
        qwen_model="qwen2.5:3b-instruct",
        qwen_threshold=0.6,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key="test-key",
        classifier_assets=("US500", "GOLD", "OIL_CRUDE"),
    )


def _items(news_ids: list[int]) -> list[ClassifiedNewsItem]:
    return [
        ClassifiedNewsItem(
            news_id=nid,
            title=f"title {nid}",
            snippet=f"snippet {nid}",
            direction="BUY",
            confidence=Decimal("0.7"),
            published_at=datetime(2026, 5, 16, 10, 0, tzinfo=UTC),
        )
        for nid in news_ids
    ]


# ── tests ────────────────────────────────────────────────────────────────────


@respx.mock
async def test_synth_buy_writes_asset_synthesis_and_signal(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """Happy path: BUY verdict -> one asset_synthesis row, one signals row,
    asset_synthesis.signal_id links the two."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="a")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_synth_payload(direction="BUY"))
    )

    async with httpx.AsyncClient() as http:
        outcome = await _make_svc(test_engine, http).synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=Decimal("55"),
            sma=Decimal("5400"),
        )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "BUY"
    assert synth.entry_price_estimate == Decimal("5440.0")
    assert synth.take_profit_price == Decimal("5500.0")

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())

    assert len(synths) == 1
    assert synths[0].asset == "US500"
    assert synths[0].direction == "BUY"
    assert synths[0].signal_id is not None
    assert len(signals) == 1
    assert signals[0].id == synths[0].signal_id
    assert signals[0].asset == "US500"
    assert signals[0].entry_price_estimate == Decimal("5440.0000")


@respx.mock
async def test_synth_none_writes_synthesis_without_signal(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """NONE verdict -> asset_synthesis row with NULL direction and signal_id;
    no signal row written."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="b")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_synth_payload(direction="NONE"))
    )

    async with httpx.AsyncClient() as http:
        outcome = await _make_svc(test_engine, http).synthesize_for_asset(
            tick_id=tick_id,
            asset="GOLD",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "NONE"

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())

    assert len(synths) == 1
    assert synths[0].direction is None
    assert synths[0].signal_id is None
    assert signals == []


async def test_synth_empty_pack_returns_none(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    """Empty classified-items list short-circuits without an LLM call."""
    tick_id = await _seed_tick(test_engine)

    async with httpx.AsyncClient() as http:
        outcome = await _make_svc(test_engine, http).synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=[],
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )

    assert outcome.synthesis is None
    async with AsyncSession(test_engine) as session:
        assert (await session.execute(select(AssetSynthesis))).scalars().all() == []


@respx.mock
async def test_synth_idempotent_per_tick_asset(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """A second synthesize call on the same (tick, asset) does not duplicate
    rows — UNIQUE(tick_id, asset) holds."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="c")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_synth_payload(direction="BUY"))
    )

    async with httpx.AsyncClient() as http:
        svc = _make_svc(test_engine, http)
        first = await svc.synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )
        second = await svc.synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )

    assert first.synthesis is not None
    assert second.synthesis is not None

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())
    # Second call hit UNIQUE(tick_id, asset) and rolled back — only one row.
    assert len(synths) == 1
    # First call wrote one signal; second call's signal insert was rolled back
    # with the AssetSynthesis insert.
    assert len(signals) == 1


@respx.mock
async def test_synth_fail_closed_when_openai_down(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """OpenAI 5xx -> None, no rows written. Per-asset isolation in the
    orchestrator catches this on its end; the service just returns None."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="d")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(500, text="Internal Server Error")
    )

    async with httpx.AsyncClient() as http:
        outcome = await _make_svc(test_engine, http).synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )

    assert outcome.synthesis is None
    # Fail-closed surfaces an error reason in band.
    assert outcome.error is not None
    async with AsyncSession(test_engine) as session:
        assert (await session.execute(select(AssetSynthesis))).scalars().all() == []
        assert (await session.execute(select(Signal))).scalars().all() == []


@respx.mock
async def test_synth_buy_with_missing_prices_collapses_to_none(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """A BUY verdict missing TP/SL is coerced to NONE rather than persisted
    with garbage prices."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="e")
    bad_body = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "direction": "BUY",
                            "confidence": 0.8,
                            # entry/tp/sl deliberately missing
                            "rationale": "but with no prices",
                        }
                    )
                }
            }
        ],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
    }
    respx.post(OPENAI_CHAT_URL).mock(return_value=httpx.Response(200, json=bad_body))

    async with httpx.AsyncClient() as http:
        outcome = await _make_svc(test_engine, http).synthesize_for_asset(
            tick_id=tick_id,
            asset="OIL_CRUDE",
            classified_items=_items([news_id]),
            quote=_quote(),
            bars=_bars(),
            rsi=None,
            sma=None,
        )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "NONE"

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())
    assert len(synths) == 1
    assert synths[0].direction is None
    assert signals == []
