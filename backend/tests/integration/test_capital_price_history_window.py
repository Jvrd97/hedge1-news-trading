"""Integration: CapitalClient.get_price_history_window — from/to query params.

Boundary: respx-mocked Capital.com REST. No DB.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.shared.clients.capital_com import CapitalClient
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())
PRICES = json.loads((CASSETTES / "capital_com_prices_daily.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
PRICES_URL = f"{BASE_URL}/api/v1/prices"
LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


def _settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
    )


@pytest.mark.asyncio
@respx.mock
async def test_price_history_window_passes_from_to_and_resolution() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    route = respx.get(url__startswith=f"{PRICES_URL}/US500").mock(
        return_value=httpx.Response(200, json=PRICES)
    )

    from_dt = datetime(2026, 5, 12, 0, 0, 0, tzinfo=UTC)
    to_dt = datetime(2026, 5, 14, 0, 0, 0, tzinfo=UTC)

    async with CapitalClient.create(_settings()) as client:
        bars = await client.get_price_history_window(
            "US500",
            resolution="MINUTE_15",
            from_dt=from_dt,
            to_dt=to_dt,
        )

    assert len(bars) == 3
    assert route.called
    sent_url = str(route.calls.last.request.url)
    assert "resolution=MINUTE_15" in sent_url
    assert "from=2026-05-12T00:00:00" in sent_url
    assert "to=2026-05-14T00:00:00" in sent_url
