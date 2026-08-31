# [review:need-review] selfreview-04
# summary: one pass over a period — every metric group, folded into the
# ReportMetrics record stored in system_reports.metrics.
"""The one thing a caller of this package does.

`collect_metrics` runs every group over one period and returns the record that
is stored as `system_reports.metrics`. The groups themselves live one to a
module; this one only decides what the period means for all of them, and which
counts one group is allowed to borrow from another.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from src.reports.metrics.cost import Cost, collect_cost
from src.reports.metrics.divergence import Divergence, collect_divergence
from src.reports.metrics.duplicates import Duplicates, collect_duplicates
from src.reports.metrics.funnel import Funnel, collect_funnel
from src.reports.metrics.refusals import Refusals, collect_refusals
from src.reports.metrics.reliability import Reliability, collect_reliability
from src.reports.metrics.seats import Seats, collect_seats
from src.reports.metrics.speed import Speed, collect_speed
from src.reports.metrics.trading import Trading, collect_trading


@dataclass(frozen=True, slots=True)
class ReportMetrics:
    """Everything one report says in numbers.

    `has_data` is the honest answer to a quiet period: the report exists, the
    counters are zero, and the reader is told the period was empty rather than
    left to guess whether the pipeline broke.
    """

    period_start: datetime
    period_end: datetime
    has_data: bool
    funnel: Funnel
    refusals: Refusals
    divergence: Divergence
    duplicates: Duplicates
    cost: Cost
    speed: Speed
    reliability: Reliability
    trading: Trading
    seats: Seats

    def as_dict(self) -> dict[str, Any]:
        """JSON-safe shape stored in `system_reports.metrics`."""
        return {
            "period_start": self.period_start.isoformat(),
            "period_end": self.period_end.isoformat(),
            "has_data": self.has_data,
            "funnel": self.funnel.as_dict(),
            "refusals": self.refusals.as_dict(),
            "divergence": self.divergence.as_dict(),
            "duplicates": self.duplicates.as_dict(),
            "cost": self.cost.as_dict(),
            "speed": self.speed.as_dict(),
            "reliability": self.reliability.as_dict(),
            "trading": self.trading.as_dict(),
            "seats": self.seats.as_dict(),
        }


async def collect_metrics(
    session: AsyncSession,
    *,
    period_start: datetime,
    period_end: datetime,
) -> ReportMetrics:
    """Every metric for `[period_start, period_end)`."""
    funnel = await collect_funnel(session, period_start, period_end)
    refusals = await collect_refusals(session, period_start, period_end)
    divergence = await collect_divergence(session, period_start, period_end)
    duplicates = await collect_duplicates(session, period_start, period_end)
    # The unit prices divide by the funnel's counts rather than by counts of
    # their own: one definition of "signal", one of "executed".
    cost = await collect_cost(
        session,
        period_start,
        period_end,
        signals=funnel.count("signals"),
        executed=funnel.count("executed"),
    )
    speed = await collect_speed(session, period_start, period_end)
    reliability = await collect_reliability(session, period_start, period_end)
    trading = await collect_trading(session, period_start, period_end)
    seats = await collect_seats(session, period_start, period_end)
    has_data = (
        any(stage.count for stage in funnel.stages)
        or any(count for _, count in refusals.by_reason)
        or cost.calls > 0
        or speed.runs > 0
    )
    return ReportMetrics(
        period_start=period_start,
        period_end=period_end,
        has_data=has_data,
        funnel=funnel,
        refusals=refusals,
        divergence=divergence,
        duplicates=duplicates,
        cost=cost,
        speed=speed,
        reliability=reliability,
        trading=trading,
        seats=seats,
    )
