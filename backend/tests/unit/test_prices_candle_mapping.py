"""Unit: raw Capital.com bid/ask OHLC bars → mid-price candles. Pure, no HTTP/DB."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from src.prices.adapters import to_candles
from src.shared.clients.capital_com.schemas import PricesResponseRaw

_RAW_ONE_BAR = {
    "prices": [
        {
            "snapshotTimeUTC": "2026-05-10T00:00:00",
            "openPrice": {"bid": "5400.0", "ask": "5402.0"},
            "highPrice": {"bid": "5450.0", "ask": "5452.0"},
            "lowPrice": {"bid": "5390.0", "ask": "5392.0"},
            "closePrice": {"bid": "5432.0", "ask": "5434.0"},
            "lastTradedVolume": "12345",
        }
    ]
}


def test_to_candles_converts_each_bid_ask_pair_to_its_midpoint() -> None:
    bars = PricesResponseRaw.model_validate(_RAW_ONE_BAR).prices
    candles = to_candles("US500", bars, resolution="DAY")

    assert len(candles) == 1
    candle = candles[0]
    assert candle.epic == "US500"
    assert candle.ts == datetime(2026, 5, 10, 0, 0, 0, tzinfo=UTC)
    assert candle.resolution == "DAY"
    assert candle.open == Decimal("5401.0")
    assert candle.high == Decimal("5451.0")
    assert candle.low == Decimal("5391.0")
    assert candle.close == Decimal("5433.0")
    assert candle.volume == Decimal("12345")


def test_to_candles_maps_missing_volume_to_none() -> None:
    raw = {
        "prices": [
            {
                "snapshotTimeUTC": "2026-05-11T00:00:00",
                "openPrice": {"bid": "1", "ask": "3"},
                "highPrice": {"bid": "1", "ask": "3"},
                "lowPrice": {"bid": "1", "ask": "3"},
                "closePrice": {"bid": "1", "ask": "3"},
            }
        ]
    }
    bars = PricesResponseRaw.model_validate(raw).prices
    candles = to_candles("GOLD", bars, resolution="DAY")

    assert candles[0].volume is None
    assert candles[0].open == Decimal("2")


def test_to_candles_preserves_bar_order_and_epic() -> None:
    raw = {
        "prices": [
            {
                "snapshotTimeUTC": f"2026-05-{day:02d}T00:00:00",
                "openPrice": {"bid": "10", "ask": "12"},
                "highPrice": {"bid": "10", "ask": "12"},
                "lowPrice": {"bid": "10", "ask": "12"},
                "closePrice": {"bid": "10", "ask": "12"},
                "lastTradedVolume": "1",
            }
            for day in (10, 11, 12)
        ]
    }
    bars = PricesResponseRaw.model_validate(raw).prices
    candles = to_candles("OIL_CRUDE", bars, resolution="DAY")

    assert [c.ts for c in candles] == [
        datetime(2026, 5, d, 0, 0, 0, tzinfo=UTC) for d in (10, 11, 12)
    ]
    assert all(c.epic == "OIL_CRUDE" for c in candles)


def test_to_candles_keeps_intraday_time_component_for_hour_resolution() -> None:
    raw = {
        "prices": [
            {
                "snapshotTimeUTC": "2026-05-10T14:00:00",
                "openPrice": {"bid": "100", "ask": "102"},
                "highPrice": {"bid": "100", "ask": "102"},
                "lowPrice": {"bid": "100", "ask": "102"},
                "closePrice": {"bid": "100", "ask": "102"},
                "lastTradedVolume": "1",
            }
        ]
    }
    bars = PricesResponseRaw.model_validate(raw).prices
    candles = to_candles("US500", bars, resolution="HOUR")

    assert candles[0].ts == datetime(2026, 5, 10, 14, 0, 0, tzinfo=UTC)
    assert candles[0].resolution == "HOUR"
