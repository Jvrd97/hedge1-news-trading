# [review:need-review] integ-tests-misc
# summary: integration — place_order/get_confirms over respx; take-profit goes out as profitLevel.
"""Integration: CapitalClient.place_order + get_confirms.

Boundary: respx-mocked Capital.com REST. No DB.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.shared.clients.capital_com import (
    CapitalClient,
    CapitalRejectedError,
    CapitalTransportError,
)
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads(
    (CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text()
)
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
POSITIONS_BUY = json.loads((CASSETTES / "capital_com_positions_buy.json").read_text())
CONFIRMS_ACCEPTED = json.loads(
    (CASSETTES / "capital_com_confirms_accepted.json").read_text()
)
CONFIRMS_REJECTED = json.loads(
    (CASSETTES / "capital_com_confirms_rejected.json").read_text()
)

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
POSITIONS_URL = f"{BASE_URL}/api/v1/positions"
CONFIRMS_URL = f"{BASE_URL}/api/v1/confirms/o_buy_ref_123"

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
async def test_place_order_returns_deal_reference() -> None:
    _mock_session()
    route = respx.post(POSITIONS_URL).mock(
        return_value=httpx.Response(200, json=POSITIONS_BUY)
    )

    async with CapitalClient.create(_settings()) as client:
        result = await client.place_order(
            epic="US500",
            direction="BUY",
            size=Decimal("1.0"),
            stop_level=Decimal("5400.0"),
            limit_level=Decimal("5500.0"),
        )

    assert result.deal_reference == "o_buy_ref_123"
    sent = json.loads(route.calls.last.request.content)
    assert sent["epic"] == "US500"
    assert sent["direction"] == "BUY"
    assert sent["stopLevel"] == 5400.0
    # Take-profit on an open position travels as `profitLevel`; `limitLevel`
    # is the working-order entry price and must not be sent here.
    assert sent["profitLevel"] == 5500.0
    assert "limitLevel" not in sent


@respx.mock
async def test_place_order_4xx_raises_rejected() -> None:
    _mock_session()
    respx.post(POSITIONS_URL).mock(
        return_value=httpx.Response(400, json={"errorCode": "error.invalid.stoplevel"})
    )

    async with CapitalClient.create(_settings()) as client:
        with pytest.raises(CapitalRejectedError):
            await client.place_order(
                epic="US500",
                direction="BUY",
                size=Decimal("1.0"),
                stop_level=Decimal("5400.0"),
                limit_level=Decimal("5500.0"),
            )


@respx.mock
async def test_place_order_5xx_raises_transport() -> None:
    _mock_session()
    respx.post(POSITIONS_URL).mock(return_value=httpx.Response(503, text="upstream down"))

    async with CapitalClient.create(_settings()) as client:
        with pytest.raises(CapitalTransportError):
            await client.place_order(
                epic="US500",
                direction="BUY",
                size=Decimal("1.0"),
                stop_level=Decimal("5400.0"),
                limit_level=Decimal("5500.0"),
            )


@respx.mock
async def test_get_confirms_parses_accepted() -> None:
    _mock_session()
    respx.get(CONFIRMS_URL).mock(
        return_value=httpx.Response(200, json=CONFIRMS_ACCEPTED)
    )

    async with CapitalClient.create(_settings()) as client:
        confirms = await client.get_confirms("o_buy_ref_123")

    assert confirms.is_accepted is True
    assert confirms.deal_id == "00DEAL123"
    assert confirms.deal_status == "ACCEPTED"


@respx.mock
async def test_get_confirms_parses_rejected() -> None:
    _mock_session()
    respx.get(CONFIRMS_URL).mock(
        return_value=httpx.Response(200, json=CONFIRMS_REJECTED)
    )

    async with CapitalClient.create(_settings()) as client:
        confirms = await client.get_confirms("o_buy_ref_123")

    assert confirms.is_accepted is False
    assert confirms.deal_id is None
    assert confirms.reason == "RISK_CHECK_FAILED"
