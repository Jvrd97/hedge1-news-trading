# [review:need-review] selfreview-04
# summary: trading result — win rate, realized P&L, time in position and the
# take-profit / stop-loss split, including the no-closed-trades case.
"""Integration: `reports.metrics` trading result over seeded trades.

A closed trade is the only row in the schema that knows what a decision was
worth. Everything before it — a signal, an intent, a confirmed order — is
still an opinion.

The period is cut on `closed_at` here and nowhere else in the report: a result
belongs to the period it was realized in, not to the one the position was
opened in. A trade opened on Monday and closed on Wednesday is Wednesday's
number.

What these tests lock down:
  * a long that closed above entry is a win, and P&L is (close - entry) x size
  * a short is the same arithmetic with the sign flipped
  * exits are split into take-profit, stop-loss and other by the closing price
  * time in position is measured from creation to close
  * zero closed trades marks the section "no data" instead of dividing by zero
  * a trade closed outside the period is not counted in it
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from src.reports.metrics import (
    EXIT_KINDS,
    EXIT_OTHER,
    EXIT_STOP_LOSS,
    EXIT_TAKE_PROFIT,
    ReportMetrics,
    collect_metrics,
)

from tests.integration._reports_seed import (
    insert_intent,
    insert_news,
    insert_signal,
    insert_trade,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
OPENED = PERIOD_START + timedelta(hours=2)
CLOSED = PERIOD_START + timedelta(hours=5)

MINUTES_IN_POSITION_MS = 3 * 60 * 60 * 1000


async def _metrics(engine: AsyncEngine) -> ReportMetrics:
    async with AsyncSession(engine) as session:
        return await collect_metrics(
            session, period_start=PERIOD_START, period_end=PERIOD_END
        )


async def _closed_trade(
    conn: AsyncConnection,
    *,
    key: str,
    asset: str,
    direction: str = "BUY",
    entry: str = "100",
    close: str = "110",
    take_profit: str = "110",
    stop_loss: str = "90",
    size: str = "2",
    created_at: datetime = OPENED,
    closed_at: datetime = CLOSED,
) -> int:
    news_id = await insert_news(conn, key=key, fetched_at=created_at)
    signal_id = await insert_signal(
        conn, news_id=news_id, asset=asset, created_at=created_at
    )
    intent_id = await insert_intent(
        conn, signal_id=signal_id, asset=asset, created_at=created_at
    )
    return await insert_trade(
        conn,
        intent_id=intent_id,
        asset=asset,
        created_at=created_at,
        status="CONFIRMED",
        closed_at=closed_at,
        closed_price=close,
        direction=direction,
        size=size,
        entry_price_estimate=entry,
        take_profit_price=take_profit,
        stop_loss_price=stop_loss,
    )


async def test_a_long_closed_above_entry_is_a_win(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="long-win", asset="US500")

    trading = (await _metrics(reports_engine)).trading

    assert trading.has_data is True
    assert trading.closed == 1
    assert trading.wins == 1
    assert trading.losses == 0
    assert trading.win_rate_pct == 100.0
    # (110 - 100) x 2
    assert trading.realized_pnl == Decimal("20.000000")


async def test_a_short_closed_below_entry_is_a_win(reports_engine: AsyncEngine) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(
            conn,
            key="short-win",
            asset="GOLD",
            direction="SELL",
            entry="100",
            close="90",
            take_profit="90",
            stop_loss="110",
        )

    trading = (await _metrics(reports_engine)).trading

    assert trading.wins == 1
    # (100 - 90) x 2 — the sign flips with the direction, not with the prices.
    assert trading.realized_pnl == Decimal("20.000000")


async def test_a_loss_lowers_the_win_rate_and_the_realized_total(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="won", asset="US500")
        await _closed_trade(
            conn, key="lost", asset="GOLD", close="90", size="1"
        )

    trading = (await _metrics(reports_engine)).trading

    assert trading.closed == 2
    assert (trading.wins, trading.losses) == (1, 1)
    assert trading.win_rate_pct == 50.0
    # +20 on the winner, -10 on the loser.
    assert trading.realized_pnl == Decimal("10.000000")
    assert trading.gross_profit == Decimal("20.000000")
    assert trading.gross_loss == Decimal("-10.000000")


async def test_a_flat_close_is_neither_a_win_nor_a_loss(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="flat", asset="US500", close="100")

    trading = (await _metrics(reports_engine)).trading

    assert (trading.wins, trading.losses, trading.flat) == (0, 0, 1)
    assert trading.win_rate_pct == 0.0
    assert trading.realized_pnl == Decimal("0.000000")


async def test_exits_are_split_by_the_closing_price(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="tp", asset="US500", close="110")
        await _closed_trade(conn, key="sl", asset="GOLD", close="90")
        await _closed_trade(conn, key="mid", asset="OIL_CRUDE", close="104")

    trading = (await _metrics(reports_engine)).trading

    assert tuple(kind for kind, _ in trading.by_exit) == EXIT_KINDS
    assert trading.exit_count(EXIT_TAKE_PROFIT) == 1
    assert trading.exit_count(EXIT_STOP_LOSS) == 1
    assert trading.exit_count(EXIT_OTHER) == 1


async def test_time_in_position_is_creation_to_close(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="held", asset="US500")

    trading = (await _metrics(reports_engine)).trading

    assert trading.avg_hold_ms == float(MINUTES_IN_POSITION_MS)
    assert trading.max_hold_ms == MINUTES_IN_POSITION_MS


async def test_no_closed_trades_is_no_data_not_a_division(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        news_id = await insert_news(conn, key="open", fetched_at=OPENED)
        signal_id = await insert_signal(
            conn, news_id=news_id, asset="US500", created_at=OPENED
        )
        intent_id = await insert_intent(
            conn, signal_id=signal_id, asset="US500", created_at=OPENED
        )
        await insert_trade(
            conn,
            intent_id=intent_id,
            asset="US500",
            created_at=OPENED,
            status="CONFIRMED",
        )

    trading = (await _metrics(reports_engine)).trading

    assert trading.opened == 1
    assert trading.closed == 0
    assert trading.has_data is False
    assert trading.win_rate_pct is None
    assert trading.avg_hold_ms is None
    assert trading.max_hold_ms is None
    assert trading.realized_pnl == Decimal("0.000000")
    # Every exit bucket still exists, at zero — the shape does not change.
    assert tuple(kind for kind, _ in trading.by_exit) == EXIT_KINDS


async def test_an_empty_period_is_no_data(reports_engine: AsyncEngine) -> None:
    trading = (await _metrics(reports_engine)).trading

    assert trading.opened == 0
    assert trading.closed == 0
    assert trading.has_data is False
    assert trading.win_rate_pct is None


async def test_a_trade_closed_after_the_period_belongs_to_the_next_one(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(
            conn,
            key="later",
            asset="US500",
            closed_at=PERIOD_END + timedelta(hours=1),
        )

    trading = (await _metrics(reports_engine)).trading

    assert trading.opened == 1
    assert trading.closed == 0


async def test_the_group_survives_a_round_trip_to_json(
    reports_engine: AsyncEngine,
) -> None:
    async with reports_engine.begin() as conn:
        await _closed_trade(conn, key="json", asset="US500")

    stored = (await _metrics(reports_engine)).as_dict()["trading"]

    assert stored["has_data"] is True
    # Money is text at a fixed scale, never a JSON float.
    assert stored["realized_pnl"] == "20.000000"
    assert stored["by_exit"] == [
        {"kind": EXIT_TAKE_PROFIT, "count": 1},
        {"kind": EXIT_STOP_LOSS, "count": 0},
        {"kind": EXIT_OTHER, "count": 0},
    ]
