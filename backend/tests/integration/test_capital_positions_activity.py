"""Integration: CapitalClient.get_open_positions + get_account_activity.

Boundary: respx-mocked Capital.com REST. No DB.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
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

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
POSITIONS_URL = f"{BASE_URL}/api/v1/positions"
ACTIVITY_URL = f"{BASE_URL}/api/v1/history/activity"

LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}

POSITIONS_RESPONSE = {
    "positions": [
        {
            "position": {
                "dealId": "00DEAL_OPEN_1",
                "direction": "BUY",
                "size": 1.5,
                "level": 26211.4,
            },
            "market": {"epic": "BTCUSD"},
        },
        {
            "position": {
                "dealId": "00DEAL_OPEN_2",
                "direction": "SELL",
                "size": 0.8,
                "level": 78073.2,
            },
            "market": {"epic": "GOLD"},
        },
    ]
}

ACTIVITY_RESPONSE = {
    "activities": [
        {
            "dateUTC": "2026-05-17T09:35:12",
            "epic": "BTCUSD",
            "dealId": "00DEAL_CLOSED_BTC",
            "type": "POSITION",
            "status": "ACCEPTED",
            "source": "SL",
            "details": {
                "dealReference": "p_ref",
                "workingOrderId": "00WO_CLOSE",
                "level": 78325.0,
                "size": 1.8,
                "direction": "BUY",
            },
        },
        {
            "dateUTC": "2026-05-17T09:29:00",
            "epic": "BTCUSD",
            "dealId": "00DEAL_CLOSED_BTC",
            "type": "POSITION",
            "status": "ACCEPTED",
            "source": "USER",
            "details": {
                "dealReference": "p_ref",
                "workingOrderId": "00WO_OPEN",
                "level": 78073.2,
                "size": 1.8,
                "direction": "SELL",
            },
        },
    ]
}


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
async def test_get_open_positions_parses_dealids_and_epics() -> None:
    _mock_session()
    respx.get(POSITIONS_URL).mock(
        return_value=httpx.Response(200, json=POSITIONS_RESPONSE)
    )

    async with CapitalClient.create(_settings()) as client:
        positions = await client.get_open_positions()

    assert {p.deal_id for p in positions} == {"00DEAL_OPEN_1", "00DEAL_OPEN_2"}
    btc = next(p for p in positions if p.epic == "BTCUSD")
    assert btc.direction == "BUY"
    assert btc.size == Decimal("1.5")


@respx.mock
async def test_get_open_positions_empty() -> None:
    _mock_session()
    respx.get(POSITIONS_URL).mock(
        return_value=httpx.Response(200, json={"positions": []})
    )

    async with CapitalClient.create(_settings()) as client:
        positions = await client.get_open_positions()

    assert positions == []


@respx.mock
async def test_get_account_activity_parses_closed_entries() -> None:
    _mock_session()
    route = respx.get(url__startswith=ACTIVITY_URL).mock(
        return_value=httpx.Response(200, json=ACTIVITY_RESPONSE)
    )

    from_dt = datetime(2026, 5, 17, 9, 0, 0, tzinfo=UTC)
    async with CapitalClient.create(_settings()) as client:
        entries = await client.get_account_activity(from_dt=from_dt)

    # Close events appear as POSITION ACCEPTED with source=SL/TP/USER —
    # NOT status=CLOSED (Capital.com never emits that).
    closes = [e for e in entries if e.source == "SL"]
    assert len(closes) == 1
    assert closes[0].deal_id == "00DEAL_CLOSED_BTC"
    assert closes[0].level == Decimal("78325.0")
    assert closes[0].working_order_id == "00WO_CLOSE"
    assert closes[0].direction == "BUY"

    request_url = str(route.calls.last.request.url)
    assert "from=2026-05-17T09:00:00" in request_url
    assert "detailed=true" in request_url
    assert "+00:00" not in request_url
