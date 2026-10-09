# [review:need-review] integ-tests-llm
# summary: ADR-0015 kill switch on the Claude CLI pipeline — spend is pre-seeded in
#          llm_calls (CLI calls cost 0), both waves stop before any CLI call.
"""Integration: ADR-0015 cost-cap kill switch.

Boundary: testcontainers Postgres + a scripted Claude CLI runner (see
`_claude_fakes`) + an in-memory Quote.

Every LLM call runs on a claude.ai subscription and records zero cost, so a
tick can no longer push itself over the cap mid-wave. What remains is the
daily cap seeded from `llm_calls`: when today's recorded spend already meets
the budget, the tracker built by `CostTracker.from_db` stops both waves with
`LLMBudgetExceededError` before a single CLI call is made. The tests pin:

  - the kill switch fires on pre-seeded spend for wave 1 (filter+classify) and
    wave 2 (consilium), with no CLI call and no new rows;
  - under the cap the consilium runs and adds nothing to the spend;
  - the per-tick idempotent re-run path stays clean with the tracker wired in.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMBudgetExceededError
from src.analysis.models import AssetSynthesis, LLMCall, NewsClassification
from src.analysis.repo import today_cost_usd
from src.analysis.schemas import ClassifiedNewsItem, SynthInputs
from src.analysis.services import AnalysisServiceImpl
from src.news.models import News
from src.shared.dto.quote import Quote

from tests.integration._claude_fakes import FakeClaudeCLI, make_service, vote, wire_cli

BUDGET = Decimal("1.00")


def _fake() -> FakeClaudeCLI:
    return FakeClaudeCLI(
        filter_verdict={"relevant": True, "confidence": 0.9, "impact": 0.9},
        classifier_verdict={"asset": "US500", "direction": "BUY", "confidence": 0.8},
        votes={
            "coordinator": vote("BUY", 0.7, entry=5440.0, tp=5500.0, sl=5400.0),
            "analyst": vote("BUY", 0.7),
            "optimist": vote("BUY", 0.7),
            "critic": vote("NONE", 0.2),
        },
    )


@pytest_asyncio.fixture
async def test_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def truncate_tables(test_engine: AsyncEngine) -> AsyncIterator[None]:
    statements = (
        "DELETE FROM trades",
        "DELETE FROM trade_intents",
        "DELETE FROM consilium_verdicts",
        "DELETE FROM consilium_turns",
        "DELETE FROM llm_calls",
        "DELETE FROM asset_synthesis",
        "DELETE FROM signals",
        "DELETE FROM news_classifications",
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


async def _seed_news(engine: AsyncEngine, hint: str) -> int:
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


async def _seed_spend(engine: AsyncEngine, news_id: int, cost: Decimal) -> None:
    """Spend already recorded today (e.g. metered calls before the switch)."""
    async with AsyncSession(engine) as session:
        session.add(
            LLMCall(
                news_id=news_id,
                model="gpt-4o-mini",
                decision="classifier",
                cost_usd=cost,
                created_at=datetime.now(UTC),
            )
        )
        await session.commit()


async def _tracker(engine: AsyncEngine) -> CostTracker:
    async with AsyncSession(engine) as session:
        return await CostTracker.from_db(session, budget_usd=BUDGET)


async def _count(engine: AsyncEngine, model: type[LLMCall | AssetSynthesis]) -> int:
    async with AsyncSession(engine) as session:
        return int((await session.execute(select(func.count()).select_from(model))).scalar_one())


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


async def _prepare(_asset: str) -> SynthInputs:
    return SynthInputs(quote=_quote(), bars=[], rsi=None, sma=None)


def _svc(
    engine: AsyncEngine, fake: FakeClaudeCLI, monkeypatch: pytest.MonkeyPatch
) -> AnalysisServiceImpl:
    svc = make_service(engine, classifier_assets=("US500", "GOLD"), daily_budget_usd=BUDGET)
    wire_cli(svc, fake, monkeypatch)
    return svc


async def test_kill_switch_stops_synth_wave_on_seeded_spend(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Today's spend already at the cap -> the consilium wave raises before
    any seat is called; no synthesis rows are written."""
    tick_id = await _seed_tick(test_engine)
    nid_us500 = await _seed_news(test_engine, hint="us500")
    nid_gold = await _seed_news(test_engine, hint="gold")
    await _seed_spend(test_engine, nid_us500, BUDGET)
    fake = _fake()
    svc = _svc(test_engine, fake, monkeypatch)

    with pytest.raises(LLMBudgetExceededError):
        await svc.run_synth_wave(
            tick_id=tick_id,
            classifications_by_asset={"US500": _items(nid_us500), "GOLD": _items(nid_gold)},
            prepare_inputs=_prepare,
            cost_tracker=await _tracker(test_engine),
        )

    assert fake.calls == []
    assert await _count(test_engine, AssetSynthesis) == 0


async def test_kill_switch_stops_filter_wave_on_seeded_spend(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Today's spend over the cap -> wave 1 raises before the filter runs;
    only the seeded llm_calls row exists and nothing is classified."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, hint="wave1")
    await _seed_spend(test_engine, news_id, BUDGET + Decimal("0.5"))
    fake = _fake()
    svc = _svc(test_engine, fake, monkeypatch)

    async with AsyncSession(test_engine) as session:
        news = await session.get(News, news_id)
        assert news is not None
        with pytest.raises(LLMBudgetExceededError):
            await svc.run_filter_and_classify_wave(
                [news], tick_id, cost_tracker=await _tracker(test_engine)
            )

    assert fake.calls == []
    assert await _count(test_engine, LLMCall) == 1
    async with AsyncSession(test_engine) as session:
        classified = (
            await session.execute(select(func.count()).select_from(NewsClassification))
        ).scalar_one()
    assert classified == 0


async def test_under_cap_consilium_runs_and_adds_no_spend(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Below the cap the wave runs; subscription calls record zero cost, so
    neither the tracker nor today's total moves."""
    tick_id = await _seed_tick(test_engine)
    nid = await _seed_news(test_engine, hint="under")
    seeded = Decimal("0.40")
    await _seed_spend(test_engine, nid, seeded)
    tracker = await _tracker(test_engine)
    svc = _svc(test_engine, _fake(), monkeypatch)

    outcomes = await svc.run_synth_wave(
        tick_id=tick_id,
        classifications_by_asset={"US500": _items(nid)},
        prepare_inputs=_prepare,
        cost_tracker=tracker,
    )

    synthesis = outcomes["US500"].synthesis
    assert synthesis is not None
    assert synthesis.direction == "BUY"
    assert await _count(test_engine, AssetSynthesis) == 1
    assert await tracker.spent_usd() == seeded
    async with AsyncSession(test_engine) as session:
        assert await today_cost_usd(session) == seeded


async def test_idempotent_rerun_no_duplicate_synthesis_rows(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second synthesize call on the same (tick, asset) under a permissive
    tracker still hits UNIQUE(tick_id, asset) and is treated as success —
    no duplicate rows, no spurious raise from the budget path."""
    tick_id = await _seed_tick(test_engine)
    nid = await _seed_news(test_engine, hint="rerun")
    svc = _svc(test_engine, _fake(), monkeypatch)
    tracker = CostTracker(budget_usd=Decimal("100"), spent_today=Decimal("0"))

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

    assert await _count(test_engine, AssetSynthesis) == 1
