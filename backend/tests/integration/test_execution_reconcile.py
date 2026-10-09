# [review:need-review] integ-tests-misc
# summary: integration — reconcile_open_trades closes broker-closed trades; the
# fake records the start of the chunked activity walk, not its last chunk.
"""Integration: reconcile_open_trades records broker-side closures.

Boundary: testcontainers Postgres + duck-typed CapitalClient stub. The reconciler's
HTTP path is exercised by `test_capital_positions_activity.py`; here we test the
diff-and-update logic against a real database.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from src.execution.api import create_trade_intent, reconcile_open_trades
from src.execution.enums import TradeStatus
from src.execution.models import Trade
from src.shared.clients.capital_com import (
    ActivityEntry,
    CapitalClient,
    OpenPosition,
)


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
    yield
    async with test_engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


class FakeCapital:
    """Minimal duck-type stand-in for CapitalClient — only the two methods the
    reconciler uses. Cast via `cast(CapitalClient, ...)` at the call site."""

    def __init__(
        self,
        *,
        open_positions: list[OpenPosition],
        activity: list[ActivityEntry],
    ) -> None:
        self._positions = open_positions
        self._activity = activity
        # The reconciler walks activity in <24h chunks up to now, so it calls
        # this many times; the lookback start is the first chunk's `from_dt`.
        self.activity_from_dt: datetime | None = None

    async def get_open_positions(self) -> list[OpenPosition]:
        return self._positions

    async def get_account_activity(
        self,
        *,
        from_dt: datetime,
        to_dt: datetime | None = None,
    ) -> list[ActivityEntry]:
        if self.activity_from_dt is None:
            self.activity_from_dt = from_dt
        return self._activity


async def _seed_signal_and_intent(
    engine: AsyncEngine,  # type: ignore[type-arg]
    *,
    url_hash: str,
    asset: str = "BTCUSD",
) -> int:
    """INSERT news + signal + return signal id."""
    async with engine.begin() as conn:
        news_id = (
            await conn.execute(
                text(
                    "INSERT INTO news"
                    " (uuid_from_elements, url_hash, url, title, snippet,"
                    " source, published_at, fetched_at)"
                    " VALUES (:h, :h, :url, 't', '', 'reuters',"
                    " now(), now())"
                    " RETURNING id"
                ),
                {"h": url_hash, "url": f"https://e.com/n/{url_hash}"},
            )
        ).scalar_one()
        signal_id = (
            await conn.execute(
                text(
                    "INSERT INTO signals"
                    " (news_id, asset, direction, confidence, entry_offset_pct,"
                    "  take_profit_pct, stop_loss_pct, reasoning, clamped, created_at)"
                    " VALUES (:nid, :asset, 'SELL', 0.8, 0.2, 1.5, 1.0, 'r', false, now())"
                    " RETURNING id"
                ),
                {"nid": news_id, "asset": asset},
            )
        ).scalar_one()
    return int(signal_id)


async def _insert_confirmed_trade(
    session: AsyncSession,
    *,
    signal_id: int,
    asset: str,
    broker_order_id: str,
    created_at: datetime,
) -> Trade:
    """Create a CONFIRMED trade directly — bypasses executor since the
    reconciler is the only unit under test here."""
    intent = await create_trade_intent(
        session,
        signal_id=signal_id,
        asset=asset,
        direction="SELL",
        size=Decimal("1.8"),
        take_profit_price=Decimal("77700.0"),
        stop_loss_price=Decimal("78325.0"),
        entry_price_estimate=Decimal("78073.2"),
    )
    trade = Trade(
        intent_id=intent.id,
        asset=intent.asset,
        direction=intent.direction,
        size=intent.size,
        entry_price_estimate=intent.entry_price_estimate,
        take_profit_price=intent.take_profit_price,
        stop_loss_price=intent.stop_loss_price,
        status=TradeStatus.CONFIRMED.value,
        broker_deal_reference="p_ref",
        broker_order_id=broker_order_id,
        created_at=created_at,
    )
    session.add(trade)
    await session.commit()
    await session.refresh(trade)
    return trade


async def test_reconcile_closes_trade_missing_from_broker_positions(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """A CONFIRMED trade whose deal_id is no longer open at the broker gets
    closed using the close price + time from /history/activity."""
    signal_id = await _seed_signal_and_intent(test_engine, url_hash="a" * 64)
    created_at = datetime(2026, 5, 17, 9, 29, 0, tzinfo=UTC)
    close_time = datetime(2026, 5, 17, 9, 35, 12)  # naive — broker style
    close_price = Decimal("78325.0")

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        trade = await _insert_confirmed_trade(
            session,
            signal_id=signal_id,
            asset="BTCUSD",
            broker_order_id="00DEAL_BTC",
            created_at=created_at,
        )

    fake = FakeCapital(
        open_positions=[],  # broker says nothing is open
        activity=[
            # Open event — POSITION ACCEPTED, USER source, original direction.
            # Bridges our stored `broker_order_id` (a working_order id) to the
            # position dealId via `details.workingOrderId`.
            ActivityEntry(
                date_utc=datetime(2026, 5, 17, 9, 29, 44),
                deal_id="00POSITION_BTC",
                epic="BTCUSD",
                type="POSITION",
                status="ACCEPTED",
                source="USER",
                deal_reference="p_ref",
                working_order_id="00DEAL_BTC",
                level=Decimal("78073.2"),
                size=Decimal("1.8"),
                direction="SELL",
            ),
            # Close event — POSITION ACCEPTED, SL source, opposite direction.
            ActivityEntry(
                date_utc=close_time,
                deal_id="00POSITION_BTC",
                epic="BTCUSD",
                type="POSITION",
                status="ACCEPTED",
                source="SL",
                deal_reference="p_ref",
                working_order_id="00CLOSE_WO",
                level=close_price,
                size=Decimal("1.8"),
                direction="BUY",
            ),
        ],
    )

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await reconcile_open_trades(session, cast(CapitalClient, fake))

    assert result.checked == 1
    assert result.closed == 1
    assert result.unresolved == 0

    async with AsyncSession(test_engine) as session:
        row = (
            await session.execute(select(Trade).where(Trade.id == trade.id))
        ).scalar_one()
    assert row.closed_at is not None
    assert row.closed_price == close_price
    # Looked-back window should precede the trade's creation by ~5 min.
    assert fake.activity_from_dt is not None
    assert fake.activity_from_dt <= created_at - timedelta(minutes=4)


async def test_reconcile_noop_when_position_still_open(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """If the broker still reports the position as open, the trade stays open."""
    signal_id = await _seed_signal_and_intent(test_engine, url_hash="b" * 64)
    created_at = datetime(2026, 5, 17, 9, 29, 0, tzinfo=UTC)

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        trade = await _insert_confirmed_trade(
            session,
            signal_id=signal_id,
            asset="BTCUSD",
            broker_order_id="00DEAL_BTC",
            created_at=created_at,
        )

    # Trade stored `broker_order_id="00DEAL_BTC"` (a working-order id, slice #1
    # style). /positions returns the *position* dealId — different. The bridge
    # is the open-activity row's `working_order_id`.
    fake = FakeCapital(
        open_positions=[
            OpenPosition(
                deal_id="00POSITION_BTC",
                epic="BTCUSD",
                direction="SELL",
                size=Decimal("1.8"),
            ),
        ],
        activity=[
            ActivityEntry(
                date_utc=datetime(2026, 5, 17, 9, 29, 44),
                deal_id="00POSITION_BTC",
                epic="BTCUSD",
                type="POSITION",
                status="ACCEPTED",
                source="USER",
                deal_reference="p_ref",
                working_order_id="00DEAL_BTC",
                level=Decimal("78073.2"),
                size=Decimal("1.8"),
                direction="SELL",
            ),
        ],
    )

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await reconcile_open_trades(session, cast(CapitalClient, fake))

    assert result.checked == 1
    assert result.closed == 0
    # Activity is always fetched now — we need it to bridge legacy stored
    # working-order ids to position dealIds before deciding open vs closed.
    assert fake.activity_from_dt is not None

    async with AsyncSession(test_engine) as session:
        row = (
            await session.execute(select(Trade).where(Trade.id == trade.id))
        ).scalar_one()
    assert row.closed_at is None


async def test_reconcile_reports_unresolved_when_close_not_in_activity(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    """Position gone from /positions but no CLOSED activity yet — we leave the
    trade open and increment `unresolved` for the next tick to retry."""
    signal_id = await _seed_signal_and_intent(test_engine, url_hash="c" * 64)
    created_at = datetime(2026, 5, 17, 9, 29, 0, tzinfo=UTC)

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        trade = await _insert_confirmed_trade(
            session,
            signal_id=signal_id,
            asset="BTCUSD",
            broker_order_id="00DEAL_BTC",
            created_at=created_at,
        )

    fake = FakeCapital(open_positions=[], activity=[])

    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await reconcile_open_trades(session, cast(CapitalClient, fake))

    assert result.closed == 0
    assert result.unresolved == 1

    async with AsyncSession(test_engine) as session:
        row = (
            await session.execute(select(Trade).where(Trade.id == trade.id))
        ).scalar_one()
    assert row.closed_at is None


async def test_reconcile_returns_zero_when_no_pending_trades(
    test_engine: AsyncEngine,  # type: ignore[type-arg]
) -> None:
    fake: Any = FakeCapital(open_positions=[], activity=[])
    async with AsyncSession(test_engine, expire_on_commit=False) as session:
        result = await reconcile_open_trades(session, fake)
    assert result == type(result)(checked=0, closed=0, unresolved=0)
