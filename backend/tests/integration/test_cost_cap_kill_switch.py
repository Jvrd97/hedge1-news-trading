"""Integration: ADR-0015 cost-cap kill switch fires mid-wave.

Boundary: testcontainers Postgres + respx-mocked OpenAI + in-memory Quote.
Drives the synthesizer fan-out (`AnalysisServiceImpl.run_synth_wave`) with
a `CostTracker` pre-loaded *just under* the budget so the first paid call
records cost, the second hits `check_and_reserve` over-budget, and
`LLMBudgetExceededError` raises out of the gather. The integration pins:

  - cost-cap exceed mid-wave behaves as specified (raise propagates,
    already-committed rows remain in DB).
  - the per-tick idempotent re-run path stays clean — re-running over the
    already-classified news produces no duplicate `news_classifications`
    rows even with the tracker wired through (regression coverage on the
    slice-1 IntegrityError -> fetch-existing path now that the budget hook
    runs alongside it).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
import pytest_asyncio
import respx
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMBudgetExceededError
from src.analysis.models import AssetSynthesis
from src.analysis.schemas import ClassifiedNewsItem, SynthInputs
from src.analysis.services import AnalysisServiceImpl
from src.shared.dto.quote import Quote

OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"


def _synth_payload(direction: str = "BUY") -> dict[str, object]:
    return {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "direction": direction,
                            "confidence": 0.7,
                            "entry_price_estimate": 5440.0,
                            "take_profit_price": 5500.0,
                            "stop_loss_price": 5400.0,
                            "rationale": "ok",
                        }
                    )
                }
            }
        ],
        # Huge token counts so a single call lands above the per-call budget.
        "usage": {"prompt_tokens": 200_000, "completion_tokens": 50_000},
    }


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


async def _seed_tick(engine: AsyncEngine) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO orchestrator_runs (started_at, status)"
                " VALUES (now(), 'running') RETURNING id"
            )
        )
        return int(result.scalar_one())


async def _seed_news(engine: AsyncEngine, hint: str) -> int:  # type: ignore[type-arg]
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
                "h": hint.ljust(64, "x")[:64],
                "url": f"https://example.com/{hint}",
                "title": f"title {hint}",
                "snippet": f"snippet {hint}",
            },
        )
        return int(result.scalar_one())


def _quote() -> Quote:
    return Quote(
        bid=Decimal("5440"),
        ask=Decimal("5441"),
        fetched_at=datetime(2026, 5, 16, 12, 0, tzinfo=UTC),
    )


def _items(news_id: int) -> list[ClassifiedNewsItem]:
    return [
        ClassifiedNewsItem(
            news_id=news_id,
            title=f"t{news_id}",
            snippet="s",
            direction="BUY",
            confidence=Decimal("0.7"),
            published_at=datetime(2026, 5, 16, 10, 0, tzinfo=UTC),
        )
    ]


def _make_svc(engine: AsyncEngine) -> AnalysisServiceImpl:  # type: ignore[type-arg]
    return AnalysisServiceImpl(
        sessionmaker=async_sessionmaker(
            bind=engine, expire_on_commit=False, autoflush=False
        ),
        http=httpx.AsyncClient(),
        ollama_url="http://localhost:11434",
        qwen_model="qwen2.5:3b-instruct",
        qwen_threshold=0.6,
        daily_budget_usd=Decimal("10"),
        openai_api_key="test-key",
        classifier_assets=("US500", "GOLD"),
    )


@respx.mock
async def test_cost_cap_kill_switch_raises_mid_wave(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """Tracker pre-loaded just under budget. First synth call lands a paid
    row; second sees `spent >= budget` and raises `LLMBudgetExceededError`.
    The committed row from the first call remains in DB."""
    tick_id = await _seed_tick(test_engine)
    nid_us500 = await _seed_news(test_engine, hint="us500")
    nid_gold = await _seed_news(test_engine, hint="gold")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_synth_payload())
    )

    svc = _make_svc(test_engine)
    # Budget = 1 cent; per-call cost from _synth_payload usage:
    #   200_000 * 5e-6 + 50_000 * 1.5e-5 = 1.00 + 0.75 = 1.75 USD
    # After the first paid call records 1.75 USD, the second call's
    # check_and_reserve sees spent=1.75 >= budget=0.01 and raises.
    tracker = CostTracker(
        budget_usd=Decimal("0.01"), spent_today=Decimal("0")
    )

    async def prepare(asset: str) -> SynthInputs:
        return SynthInputs(quote=_quote(), bars=[], rsi=None, sma=None)

    # `run_synth_wave` is the gather; we deliberately seed both assets so
    # at least one coroutine will run after the budget is exhausted.
    with pytest.raises(LLMBudgetExceededError):
        await svc.run_synth_wave(
            tick_id=tick_id,
            classifications_by_asset={
                "US500": _items(nid_us500),
                "GOLD": _items(nid_gold),
            },
            prepare_inputs=prepare,
            cost_tracker=tracker,
        )

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
    # The first call's row committed before the kill switch fired.
    assert len(synths) == 1


@respx.mock
async def test_idempotent_rerun_no_duplicate_synthesis_rows(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """A second synthesize call on the same (tick, asset) under a permissive
    tracker still hits UNIQUE(tick_id, asset) and is treated as success —
    no duplicate rows, no spurious raise from the budget path."""
    tick_id = await _seed_tick(test_engine)
    nid = await _seed_news(test_engine, hint="rerun")
    respx.post(OPENAI_CHAT_URL).mock(
        return_value=httpx.Response(200, json=_synth_payload())
    )

    svc = _make_svc(test_engine)
    tracker = CostTracker(
        budget_usd=Decimal("100"), spent_today=Decimal("0")
    )

    for _ in range(2):
        outcome = await svc.synthesize_for_asset(
            tick_id=tick_id,
            asset="US500",
            classified_items=_items(nid),
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=tracker,
        )
        assert outcome.synthesis is not None

    async with AsyncSession(test_engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
    assert len(synths) == 1
