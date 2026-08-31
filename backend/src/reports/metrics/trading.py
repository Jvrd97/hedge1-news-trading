# [review:need-review] selfreview-04
# summary: trading result — win rate, realized P&L, time in position and the
# take-profit / stop-loss split, over the trades closed in the period.
"""What the decisions were actually worth.

Every other group in this report measures work: articles read, verdicts cast,
money spent. This one is the only one that measures outcome, and it can only
speak about a position that has been closed — an open trade has a paper number
that changes with the next tick, which is not a result.

The period is cut on `closed_at` here and nowhere else in the report. A result
belongs to the period it was realized in: a position opened on Monday and
closed on Wednesday is Wednesday's number, and counting it on Monday would
mean a report could change after it was written.

With no closed trade the whole group is `has_data: false` and every rate is
`None`. That is the current state of the system, and it is the reason none of
the arithmetic here divides without checking first.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.execution.enums import Direction
from src.execution.models import Trade
from src.reports.metrics.common import (
    ZERO_MONEY,
    average,
    count_in_period,
    money,
    money_text,
    share,
)

# The position hit its take-profit level, its stop-loss level, or was closed
# at neither — by hand, by the broker, or by an expiry.
EXIT_TAKE_PROFIT = "take_profit"
EXIT_STOP_LOSS = "stop_loss"
EXIT_OTHER = "other"

# Fixed order, so the stored JSON and the UI table never reshuffle.
EXIT_KINDS: tuple[str, ...] = (EXIT_TAKE_PROFIT, EXIT_STOP_LOSS, EXIT_OTHER)

_MS_PER_SECOND = 1000


@dataclass(frozen=True, slots=True)
class Trading:
    """The realized result of the period.

    `has_data` is what separates "nothing was closed" from "everything closed
    flat". Both give a zero P&L; only one of them is a measurement.

    `unpriced_closes` counts positions marked closed with no `closed_price`.
    They are left out of every number here — a close without a price cannot be
    valued — and counted separately rather than silently dropped, because a
    growing count there means the close listener is writing half a row.

    `realized_pnl` is `(close - entry) x size`, signed by the direction, in the
    instrument's price units — the same arithmetic the trades table shows
    live, so the two never disagree. `gross_loss` is negative.
    """

    opened: int
    closed: int
    unpriced_closes: int
    has_data: bool
    wins: int
    losses: int
    flat: int
    win_rate_pct: float | None
    realized_pnl: Decimal
    gross_profit: Decimal
    gross_loss: Decimal
    avg_hold_ms: float | None
    max_hold_ms: int | None
    by_exit: tuple[tuple[str, int], ...]

    def exit_count(self, kind: str) -> int:
        """Closes of one kind. Raises `KeyError` on an unknown kind."""
        for name, count in self.by_exit:
            if name == kind:
                return count
        raise KeyError(kind)

    def as_dict(self) -> dict[str, Any]:
        return {
            "opened": self.opened,
            "closed": self.closed,
            "unpriced_closes": self.unpriced_closes,
            "has_data": self.has_data,
            "wins": self.wins,
            "losses": self.losses,
            "flat": self.flat,
            "win_rate_pct": self.win_rate_pct,
            "realized_pnl": money_text(self.realized_pnl),
            "gross_profit": money_text(self.gross_profit),
            "gross_loss": money_text(self.gross_loss),
            "avg_hold_ms": self.avg_hold_ms,
            "max_hold_ms": self.max_hold_ms,
            "by_exit": [{"kind": kind, "count": count} for kind, count in self.by_exit],
        }


async def collect_trading(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Trading:
    """Value every position closed in the period, and say nothing about the rest.

    The valuation runs in Python over `Decimal` rows rather than in SQL: the
    sign depends on the direction and the exit depends on which of two levels
    the closing price reached, and a `CASE` expression spanning both would put
    the definition of a win inside a query nobody reads.
    """
    opened = int(
        (
            await session.execute(
                count_in_period(Trade, Trade.created_at, period_start, period_end)
            )
        ).scalar_one()
    )
    rows = await session.execute(
        select(
            Trade.direction,
            Trade.size,
            Trade.entry_price_estimate,
            Trade.closed_price,
            Trade.take_profit_price,
            Trade.stop_loss_price,
            Trade.created_at,
            Trade.closed_at,
        ).where(
            Trade.closed_at.is_not(None),
            Trade.closed_at >= period_start,
            Trade.closed_at < period_end,
        )
    )

    closed = 0
    unpriced = 0
    wins = 0
    losses = 0
    flat = 0
    realized = ZERO_MONEY
    gross_profit = ZERO_MONEY
    gross_loss = ZERO_MONEY
    total_hold_ms = 0.0
    max_hold_ms: int | None = None
    exits: dict[str, int] = dict.fromkeys(EXIT_KINDS, 0)

    for direction, size, entry, close, take_profit, stop_loss, created_at, closed_at in rows:
        if close is None:
            unpriced += 1
            continue
        closed += 1
        pnl = _pnl(str(direction), Decimal(size), Decimal(entry), Decimal(close))
        realized += pnl
        if pnl > ZERO_MONEY:
            wins += 1
            gross_profit += pnl
        elif pnl < ZERO_MONEY:
            losses += 1
            gross_loss += pnl
        else:
            flat += 1
        exits[
            _exit_kind(
                str(direction), Decimal(close), Decimal(take_profit), Decimal(stop_loss)
            )
        ] += 1
        held_ms = round((closed_at - created_at).total_seconds() * _MS_PER_SECOND)
        total_hold_ms += held_ms
        max_hold_ms = held_ms if max_hold_ms is None else max(max_hold_ms, held_ms)

    return Trading(
        opened=opened,
        closed=closed,
        unpriced_closes=unpriced,
        has_data=closed > 0,
        wins=wins,
        losses=losses,
        flat=flat,
        win_rate_pct=share(wins, closed or None),
        realized_pnl=money(realized),
        gross_profit=money(gross_profit),
        gross_loss=money(gross_loss),
        avg_hold_ms=average(total_hold_ms, closed),
        max_hold_ms=max_hold_ms,
        by_exit=tuple((kind, exits[kind]) for kind in EXIT_KINDS),
    )


def _pnl(direction: str, size: Decimal, entry: Decimal, close: Decimal) -> Decimal:
    """Realized profit in price units x size. A short profits when price falls."""
    delta = entry - close if direction == Direction.SELL else close - entry
    return delta * size


def _exit_kind(
    direction: str, close: Decimal, take_profit: Decimal, stop_loss: Decimal
) -> str:
    """Which level the close reached, read in the direction of the position.

    A long closes at take-profit when the price got at least that high and at
    stop-loss when it got at least that low; a short is the mirror image.
    Anything between the two levels is `other`: closed by hand, by the broker,
    or by an expiry, and lumping it into either bucket would credit the levels
    with an exit they did not cause.
    """
    if direction == Direction.SELL:
        if close <= take_profit:
            return EXIT_TAKE_PROFIT
        return EXIT_STOP_LOSS if close >= stop_loss else EXIT_OTHER
    if close >= take_profit:
        return EXIT_TAKE_PROFIT
    return EXIT_STOP_LOSS if close <= stop_loss else EXIT_OTHER
