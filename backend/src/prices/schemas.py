"""Public DTOs for the prices module."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Candle:
    """One daily OHLC candle — mid prices (the bid/ask midpoint per OHLC point).

    `volume` is nullable: Capital.com omits `lastTradedVolume` for some
    instruments.
    """

    epic: str
    ts: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal | None
