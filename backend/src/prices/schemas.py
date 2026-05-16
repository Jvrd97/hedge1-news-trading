"""Public DTOs for the prices module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class Candle:
    """One OHLC candle — mid prices (the bid/ask midpoint per OHLC point).

    ``ts`` is the bar's UTC timestamp; ``resolution`` is the Capital.com bar
    granularity (``DAY``, ``HOUR``, ``MINUTE`` …) and is part of the natural
    key alongside ``(epic, ts)``. ``volume`` is nullable: Capital.com omits
    ``lastTradedVolume`` for some instruments.
    """

    epic: str
    ts: datetime
    resolution: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
