"""Capital.com raw bars → mid-price `Candle` mapping, plus the fetch wrapper.

`to_candles` is a pure function (no HTTP, no DB) so the bid/ask→mid arithmetic
is unit-testable from hand-crafted fixtures.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from src.prices.schemas import Candle
from src.shared.clients.capital_com.schemas import PriceBarRaw, _OhlcPair

if TYPE_CHECKING:
    from src.shared.clients.capital_com import CapitalClient

_MID_DIVISOR = Decimal("2")


def _mid(pair: _OhlcPair) -> Decimal:
    return (pair.bid + pair.ask) / _MID_DIVISOR


def to_candles(epic: str, bars: list[PriceBarRaw]) -> list[Candle]:
    """Map raw bid/ask OHLC bars to mid-price candles, preserving order."""
    return [
        Candle(
            epic=epic,
            ts=bar.snapshot_time_utc.date(),
            open=_mid(bar.open_price),
            high=_mid(bar.high_price),
            low=_mid(bar.low_price),
            close=_mid(bar.close_price),
            volume=bar.last_traded_volume,
        )
        for bar in bars
    ]


async def fetch_history(
    client: CapitalClient,
    epic: str,
    *,
    max_bars: int,
) -> list[Candle]:
    """Pull up to `max_bars` daily bars for one epic and map them to mid candles."""
    bars = await client.get_price_history(epic, resolution="DAY", max_bars=max_bars)
    return to_candles(epic, bars)
