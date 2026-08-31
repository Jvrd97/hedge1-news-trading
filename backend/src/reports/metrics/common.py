# [review:need-review] selfreview-04
# summary: helpers every metric group shares — period-scoped row counts,
# shares, money at ledger scale, and millisecond averages.
"""Pieces every metric group is built from.

Nothing here knows what a funnel or a consilium seat is. What it does hold are
the rules no two groups may answer differently: a period is half-open, a share
of nothing is `None` rather than zero, and money is quantized to the scale the
ledger column stores it at.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Mapped

# Percentages are rounded so the stored JSON of one period is one value, not a
# float that shifts in its last digit between two equal collections.
_PCT_DIGITS = 2
_PCT_SCALE = 100.0

# `llm_calls.cost_usd` is NUMERIC(10, 6); money is quantized to the same scale
# so two collections of one period produce the same string.
_MONEY_DIGITS = Decimal("0.000001")
ZERO_MONEY = Decimal("0")

_MS_PER_SECOND = 1000
# Averages are rounded for the same reason percentages are.
_MS_DIGITS = 1


def count_in_period(
    entity: type[Any],
    timestamp: Mapped[datetime],
    period_start: datetime,
    period_end: datetime,
    *extra: ColumnElement[bool],
) -> Select[tuple[int]]:
    """Rows of `entity` whose `timestamp` falls in the half-open period."""
    return (
        select(func.count())
        .select_from(entity)
        .where(timestamp >= period_start, timestamp < period_end, *extra)
    )


def share(count: int, total: int | None) -> float | None:
    """`count` as a percentage of `total`, or `None` when there is no total.

    A share of nothing is not a number, and reporting it as 0% would read as a
    loss that never happened.
    """
    if total is None or total == 0:
        return None
    return round(count * _PCT_SCALE / total, _PCT_DIGITS)


def money(value: Decimal) -> Decimal:
    """Money at the scale the ledger column stores it."""
    return value.quantize(_MONEY_DIGITS, rounding=ROUND_HALF_UP)


def money_text(value: Decimal) -> str:
    """JSONB has no decimal type; money travels as text and is never a float."""
    return str(money(value))


def optional_money_text(value: Decimal | None) -> str | None:
    return None if value is None else money_text(value)


def per_unit(total: Decimal, units: int) -> Decimal | None:
    """Price of one unit, or `None` when there were none to divide by."""
    return None if units <= 0 else money(total / units)


def to_ms(seconds: Any) -> int | None:
    """Postgres reports an interval in seconds; the report speaks milliseconds."""
    return None if seconds is None else round(float(seconds) * _MS_PER_SECOND)


def average(total: float, count: int) -> float | None:
    """Mean, or `None` when there was nothing to average."""
    return None if count == 0 else round(total / count, _MS_DIGITS)
