"""Integration: RiskServiceImpl.evaluate_and_persist gate logic.

Boundary: testcontainers Postgres (only the happy path persists) + lightweight
fakes for the portfolio / execution / capital collaborators. Each rejection path
returns None; the happy path persists exactly one trade_intents row.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.analysis.api import Direction, SignalDTO
from src.execution.models import TradeIntent
from src.portfolio.schemas import AccountSnapshotDTO
from src.risk.services import RiskServiceImpl
from src.shared.clients.capital_com import DealingRules, MarketDetails
from src.shared.dto.quote import Quote

# ── fakes for risk's collaborators ───────────────────────────────────────────


class _FakePortfolio:
    def __init__(self, equity: Decimal) -> None:
        self._equity = equity

    async def snapshot_account(self) -> AccountSnapshotDTO:
        return AccountSnapshotDTO(
            account_id="X",
            currency="EUR",
            balance=self._equity,
            available=self._equity,
            profit_loss=Decimal("0"),
            synced_at=datetime.now(UTC),
        )


class _FakeExecution:
    def __init__(self, *, has_active: bool = False) -> None:
        self.has_active = has_active

    async def has_active_trade_for_asset(self, asset: str) -> bool:
        return self.has_active


class _FakeCapital:
    def __init__(
        self,
        *,
        bid: str = "5440",
        ask: str = "5441",
        min_deal_size: str = "0.001",
        min_stop_distance: str = "0.5",
        deal_size_step: str = "0.001",
    ) -> None:
        self._bid = Decimal(bid)
        self._ask = Decimal(ask)
        self._rules = DealingRules(
            min_deal_size=Decimal(min_deal_size),
            min_stop_distance=Decimal(min_stop_distance),
            deal_size_step=Decimal(deal_size_step),
        )

    async def get_quote(self, epic: str) -> Quote:
        return Quote(bid=self._bid, ask=self._ask, fetched_at=datetime.now(UTC))

    async def get_market_details(self, epic: str) -> MarketDetails:
        return MarketDetails(epic=epic, dealing_rules=self._rules)


def _signal(
    *,
    signal_id: int = 999,
    direction: Direction = Direction.BUY,
    entry: str = "5441",
    take_profit: str = "5500",
    stop_loss: str = "5400",
    confidence: str = "0.75",
) -> SignalDTO:
    return SignalDTO(
        id=signal_id,
        news_id=1,
        asset="US500",
        direction=direction,
        confidence=Decimal(confidence),
        entry_offset_pct=Decimal("0.2"),
        take_profit_pct=Decimal("1.5"),
        stop_loss_pct=Decimal("1.0"),
        entry_price_estimate=Decimal(entry),
        take_profit_price=Decimal(take_profit),
        stop_loss_price=Decimal(stop_loss),
        reasoning="r",
        clamped=False,
        quote_fetched_at=None,
        processed_at=None,
        created_at=datetime.now(UTC),
    )


def _risk(
    session: AsyncSession,
    *,
    portfolio: _FakePortfolio | None = None,
    execution: _FakeExecution | None = None,
    capital: _FakeCapital | None = None,
) -> RiskServiceImpl:
    return RiskServiceImpl(
        session=session,
        portfolio=portfolio or _FakePortfolio(Decimal("100000")),  # type: ignore[arg-type]
        execution=execution or _FakeExecution(),  # type: ignore[arg-type]
        capital_client=capital or _FakeCapital(),  # type: ignore[arg-type]
        max_position_pct=Decimal("0.10"),
    )


# ── fixtures ─────────────────────────────────────────────────────────────────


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
        "DELETE FROM signals",
        "DELETE FROM news",
    )
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))
        # Risk now validates signal.asset against capital_com_epics — seed the
        # epic that fixture signals use so the gate passes.
        await conn.execute(
            text(
                "INSERT INTO capital_com_epics (epic, tradeable) VALUES ('US500', true)"
                " ON CONFLICT (epic) DO UPDATE SET tradeable = EXCLUDED.tradeable"
            )
        )
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


async def _seed_signal(engine: AsyncEngine) -> int:  # type: ignore[type-arg]
    async with engine.begin() as conn:
        news_id = (
            await conn.execute(
                text(
                    "INSERT INTO news"
                    " (uuid_from_elements, url_hash, url, title, snippet, source,"
                    "  published_at, fetched_at)"
                    " VALUES (:u, :h, 'https://e.com/n', 't', '', 'reuters', now(), now())"
                    " RETURNING id"
                ),
                {"u": "u" * 64, "h": "r" * 64},
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence, entry_offset_pct,"
                    "  take_profit_pct, stop_loss_pct, reasoning, clamped, created_at)"
                    " VALUES (:nid, 'SPY', 'BUY', 0.8, 0.2, 1.5, 1.0, 'r', false, now())"
                    " RETURNING id"
                ),
                {"nid": news_id},
            )
        ).scalar_one()
    return int(signal_id)


# ── tests ────────────────────────────────────────────────────────────────────


async def test_none_direction_returns_none(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await _risk(session).evaluate_and_persist(
            _signal(direction=Direction.NONE)
        )
    assert result is None


async def test_active_trade_returns_none(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await _risk(
            session, execution=_FakeExecution(has_active=True)
        ).evaluate_and_persist(_signal())
    assert result is None


async def test_nonsensical_tp_sl_returns_none(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    # BUY with take_profit BELOW entry — wrong side.
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await _risk(session).evaluate_and_persist(
            _signal(direction=Direction.BUY, entry="5441", take_profit="5400", stop_loss="5300")
        )
    assert result is None


async def test_size_below_min_returns_none(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    # Tiny equity -> computed size rounds below the broker's min_deal_size.
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await _risk(
            session,
            portfolio=_FakePortfolio(Decimal("1")),
            capital=_FakeCapital(min_deal_size="1.0", deal_size_step="1.0"),
        ).evaluate_and_persist(_signal())
    assert result is None


async def test_happy_path_persists_a_trade_intent(test_engine: AsyncEngine) -> None:  # type: ignore[type-arg]
    signal_id = await _seed_signal(test_engine)
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        intent = await _risk(session).evaluate_and_persist(
            _signal(signal_id=signal_id)
        )

    assert intent is not None
    assert intent.signal_id == signal_id
    assert intent.asset == "US500"
    assert intent.direction == "BUY"
    assert intent.size > Decimal("0")

    async with AsyncSession(test_engine) as session:
        rows = list((await session.execute(select(TradeIntent))).scalars())
    assert len(rows) == 1
    assert rows[0].signal_id == signal_id
