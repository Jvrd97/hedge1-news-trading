"""Integration: CapitalClient.get_quote + get_market_details (per-instance cache).

Boundary: respx-mocked Capital.com REST. No DB.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import httpx
import respx
from pydantic import SecretStr
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads(
    (CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text()
)
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
MARKET_US500 = json.loads((CASSETTES / "capital_com_market_us500.json").read_text())
QUOTE_US500 = json.loads((CASSETTES / "capital_com_quote_us500.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
MARKET_URL = f"{BASE_URL}/api/v1/markets/US500"

LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
    )


def _mock_session() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))


@respx.mock
async def test_get_quote_parses_bid_ask_and_fetched_at() -> None:
    _mock_session()
    respx.get(MARKET_URL).mock(return_value=httpx.Response(200, json=QUOTE_US500))

    async with CapitalClient.create(_settings()) as client:
        quote = await client.get_quote("US500")

    assert quote.bid == Decimal("5440.0")
    assert quote.ask == Decimal("5441.0")
    assert quote.mid() == Decimal("5440.5")
    assert isinstance(quote.fetched_at, datetime)


@respx.mock
async def test_get_quote_succeeds_when_dealing_rules_incomplete() -> None:
    """A quote read must not fail when the broker omits a dealing-rules field.

    Regression: US500 on the demo account returns `dealingRules` without
    `minNormalStopOrLimitDistance`, which crashed the hourly chain — `get_quote`
    needs only the `snapshot` block and must not validate dealing rules.
    """
    _mock_session()
    incomplete = {
        "instrument": {"epic": "US500"},
        "dealingRules": {
            "minStepDistance": {"unit": "POINTS", "value": 1.0},
            "marketOrderPreference": "NOT_AVAILABLE",
        },
        "snapshot": {"bid": 5440.0, "offer": 5441.0},
    }
    respx.get(MARKET_URL).mock(return_value=httpx.Response(200, json=incomplete))

    async with CapitalClient.create(_settings()) as client:
        quote = await client.get_quote("US500")

    assert quote.bid == Decimal("5440.0")
    assert quote.ask == Decimal("5441.0")


@respx.mock
async def test_get_market_details_parses_dealing_rules() -> None:
    _mock_session()
    respx.get(MARKET_URL).mock(return_value=httpx.Response(200, json=MARKET_US500))

    async with CapitalClient.create(_settings()) as client:
        details = await client.get_market_details("US500")

    assert details.epic == "US500"
    assert details.dealing_rules.min_deal_size == Decimal("0.1")
    assert details.dealing_rules.min_stop_distance == Decimal("0.6")
    assert details.dealing_rules.deal_size_step == Decimal("1.0")


@respx.mock
async def test_get_market_details_cached_per_instance() -> None:
    """Second get_market_details call for the same epic hits the cache — no HTTP."""
    _mock_session()
    market_route = respx.get(MARKET_URL).mock(
        return_value=httpx.Response(200, json=MARKET_US500)
    )

    async with CapitalClient.create(_settings()) as client:
        first = await client.get_market_details("US500")
        second = await client.get_market_details("US500")

    assert first is second
    assert market_route.call_count == 1


@respx.mock
async def test_get_quote_is_not_cached() -> None:
    """Quotes are live — each get_quote call must hit the broker."""
    _mock_session()
    quote_route = respx.get(MARKET_URL).mock(
        return_value=httpx.Response(200, json=QUOTE_US500)
    )

    async with CapitalClient.create(_settings()) as client:
        await client.get_quote("US500")
        await client.get_quote("US500")

    assert quote_route.call_count == 2
