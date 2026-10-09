# [review:need-review] integ-tests-llm
# summary: stage-2 consilium synthesis over a scripted `claude -p` runner (was a
#          respx-mocked single gpt-5.5 synthesizer call).
"""Integration: stage-2 per-asset synthesis (ADR-0024, consilium).

Boundary: testcontainers Postgres + a scripted Claude CLI runner behind every
consilium seat (see `_claude_fakes`) + an in-memory Quote. The synthesis reads
classified news from an in-memory list (orchestrator hand-off), so stage 1 is
not exercised here — these tests pin the synthesis service contract.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.models import AssetSynthesis, LLMCall, Signal
from src.analysis.schemas import ClassifiedNewsItem, Outcome
from src.analysis.services import AnalysisServiceImpl
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

from tests.integration._claude_fakes import (
    SEAT_MODEL,
    FakeClaudeCLI,
    Verdict,
    make_service,
    vote,
    wire_cli,
)

BUY_WITH_PRICES = vote("BUY", 0.72, entry=5440.0, tp=5500.0, sl=5400.0)


def _majority_buy() -> dict[str, Verdict | None]:
    """Coordinator, analyst and optimist BUY; critic abstains below the veto bar."""
    return {
        "coordinator": BUY_WITH_PRICES,
        "analyst": vote("BUY", 0.7),
        "optimist": vote("BUY", 0.75),
        "critic": vote("NONE", 0.3),
    }


# ── fixtures ────────────────────────────────────────────────────────────────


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


def _svc(
    engine: AsyncEngine, fake: FakeClaudeCLI, monkeypatch: pytest.MonkeyPatch
) -> AnalysisServiceImpl:
    svc = make_service(engine)
    wire_cli(svc, fake, monkeypatch)
    return svc


async def _synthesize(
    svc: AnalysisServiceImpl,
    *,
    tick_id: int,
    asset: str,
    news_ids: list[int],
    with_indicators: bool = False,
) -> Outcome:
    return await svc.synthesize_for_asset(
        tick_id=tick_id,
        asset=asset,
        classified_items=_items(news_ids),
        quote=_quote(),
        bars=_bars(),
        rsi=Decimal("55") if with_indicators else None,
        sma=Decimal("5400") if with_indicators else None,
    )


async def _rows(engine: AsyncEngine) -> tuple[list[AssetSynthesis], list[Signal]]:
    async with AsyncSession(engine) as session:
        synths = list((await session.execute(select(AssetSynthesis))).scalars())
        signals = list((await session.execute(select(Signal))).scalars())
    return synths, signals


# ── tests ────────────────────────────────────────────────────────────────────


async def test_synth_buy_writes_asset_synthesis_and_signal(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Majority BUY -> one asset_synthesis row, one signals row with the
    coordinator's prices, asset_synthesis.signal_id links the two, and every
    seat turn is recorded in llm_calls at zero cost."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="a")
    fake = FakeClaudeCLI(votes=_majority_buy())

    outcome = await _synthesize(
        _svc(test_engine, fake, monkeypatch),
        tick_id=tick_id,
        asset="US500",
        news_ids=[news_id],
        with_indicators=True,
    )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "BUY"
    assert synth.entry_price_estimate == Decimal("5440.0")
    assert synth.take_profit_price == Decimal("5500.0")

    synths, signals = await _rows(test_engine)
    assert len(synths) == 1
    assert synths[0].asset == "US500"
    assert synths[0].direction == "BUY"
    assert synths[0].signal_id is not None
    assert len(signals) == 1
    assert signals[0].id == synths[0].signal_id
    assert signals[0].asset == "US500"
    assert signals[0].entry_price_estimate == Decimal("5440.0000")

    async with AsyncSession(test_engine) as session:
        turn_calls = list(
            (
                await session.execute(select(LLMCall).where(LLMCall.decision == "consilium_turn"))
            ).scalars()
        )
    assert turn_calls
    assert all(c.model == SEAT_MODEL for c in turn_calls)
    assert all(c.cost_usd == 0 for c in turn_calls)
    assert all(c.synthesis_id == synths[0].id for c in turn_calls)


async def test_synth_none_writes_synthesis_without_signal(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every seat abstains -> asset_synthesis row with NULL direction and
    signal_id; no signal row written."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="b")
    abstain = vote("NONE", 0.4)
    fake = FakeClaudeCLI(
        votes={"coordinator": abstain, "analyst": abstain, "optimist": abstain, "critic": abstain}
    )

    outcome = await _synthesize(
        _svc(test_engine, fake, monkeypatch), tick_id=tick_id, asset="GOLD", news_ids=[news_id]
    )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "NONE"
    synths, signals = await _rows(test_engine)
    assert len(synths) == 1
    assert synths[0].direction is None
    assert synths[0].signal_id is None
    assert signals == []


async def test_synth_empty_pack_returns_none(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Empty classified-items list short-circuits without a CLI call."""
    tick_id = await _seed_tick(test_engine)
    fake = FakeClaudeCLI(votes=_majority_buy())

    outcome = await _synthesize(
        _svc(test_engine, fake, monkeypatch), tick_id=tick_id, asset="US500", news_ids=[]
    )

    assert outcome.synthesis is None
    assert fake.calls == []
    synths, _ = await _rows(test_engine)
    assert synths == []


async def test_synth_idempotent_per_tick_asset(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second synthesize call on the same (tick, asset) does not duplicate
    rows — UNIQUE(tick_id, asset) holds."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="c")
    svc = _svc(test_engine, FakeClaudeCLI(votes=_majority_buy()), monkeypatch)

    first = await _synthesize(svc, tick_id=tick_id, asset="US500", news_ids=[news_id])
    second = await _synthesize(svc, tick_id=tick_id, asset="US500", news_ids=[news_id])

    assert first.synthesis is not None
    assert second.synthesis is not None
    synths, signals = await _rows(test_engine)
    # Second call hit UNIQUE(tick_id, asset) and rolled back — only one row,
    # and its signal insert was rolled back with it.
    assert len(synths) == 1
    assert len(signals) == 1


async def test_synth_fail_closed_when_cli_down(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every CLI call fails -> no transcript, Outcome.fail in band, no rows.
    Per-asset isolation in the orchestrator handles the rest."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="d")

    outcome = await _synthesize(
        _svc(test_engine, FakeClaudeCLI(down=True), monkeypatch),
        tick_id=tick_id,
        asset="US500",
        news_ids=[news_id],
    )

    assert outcome.synthesis is None
    assert outcome.error == "synth_unavailable"
    synths, signals = await _rows(test_engine)
    assert synths == []
    assert signals == []


async def test_synth_buy_with_missing_prices_collapses_to_none(
    test_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A BUY majority whose coordinator returned no TP/SL is coerced to NONE
    rather than persisted with garbage prices."""
    tick_id = await _seed_tick(test_engine)
    news_id = await _seed_news(test_engine, news_id_hint="e")
    votes = _majority_buy() | {"coordinator": vote("BUY", 0.8)}  # entry/tp/sl missing

    outcome = await _synthesize(
        _svc(test_engine, FakeClaudeCLI(votes=votes), monkeypatch),
        tick_id=tick_id,
        asset="OIL_CRUDE",
        news_ids=[news_id],
    )
    synth = outcome.synthesis

    assert synth is not None
    assert synth.direction == "NONE"
    assert synth.raw_response is not None
    assert synth.raw_response["decision"] == "prices_missing"
    synths, signals = await _rows(test_engine)
    assert len(synths) == 1
    assert synths[0].direction is None
    assert signals == []
