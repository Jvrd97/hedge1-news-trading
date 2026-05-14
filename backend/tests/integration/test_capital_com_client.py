"""Integration: CapitalClient.create — login + preferences refusal/proceed.

Boundary: respx-mocked Capital.com REST. No DB.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from pydantic import SecretStr
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    IncompatibleAccountConfig,
)
from src.shared.config import Settings

CASSETTES = Path(__file__).parents[1] / ".cassettes"
PREFS_OFF = json.loads((CASSETTES / "capital_com_account_prefs_hedging_off.json").read_text())
PREFS_ON = json.loads((CASSETTES / "capital_com_account_prefs_hedging_on.json").read_text())
ACCOUNTS = json.loads((CASSETTES / "capital_com_accounts.json").read_text())
SESSION_BODY = json.loads((CASSETTES / "capital_com_session.json").read_text())

BASE_URL = "https://demo-api-capital.backend-capital.com"
SESSION_URL = f"{BASE_URL}/api/v1/session"
PREFS_URL = f"{BASE_URL}/api/v1/accounts/preferences"
ACCOUNTS_URL = f"{BASE_URL}/api/v1/accounts"

LOGIN_HEADERS = {"CST": "test-cst", "X-SECURITY-TOKEN": "test-token"}


def _settings(allow_hedging: bool = False) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_api_key="test-api-key",
        capital_com_identifier="user@example.com",
        capital_com_password=SecretStr("hunter2"),
        capital_com_base_url=BASE_URL,
        allow_hedging_mode=allow_hedging,
    )


@respx.mock
async def test_create_succeeds_when_hedging_off() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))

    async with CapitalClient.create(_settings()) as client:
        prefs = await client.get_account_preferences()

    assert prefs.hedging_mode is False


@respx.mock
async def test_create_refuses_when_hedging_on_and_not_allowed() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_ON))

    with pytest.raises(IncompatibleAccountConfig):
        async with CapitalClient.create(_settings()) as _:
            pass


@respx.mock
async def test_create_proceeds_when_hedging_on_but_allowed() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_ON))

    async with CapitalClient.create(_settings(allow_hedging=True)) as client:
        prefs = await client.get_account_preferences()

    assert prefs.hedging_mode is True


@respx.mock
async def test_get_account_returns_preferred_account_flattened() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    respx.get(ACCOUNTS_URL).mock(return_value=httpx.Response(200, json=ACCOUNTS))

    async with CapitalClient.create(_settings()) as client:
        account = await client.get_account()

    assert account.account_id == "12345678"
    assert account.currency == "EUR"
    assert float(account.balance) == 1000.0
    assert float(account.available) == 987.5
    assert float(account.profit_loss) == 12.5


@respx.mock
async def test_login_401_raises_auth_error() -> None:
    respx.post(SESSION_URL).mock(return_value=httpx.Response(401, text="bad creds"))

    with pytest.raises(CapitalAuthError):
        async with CapitalClient.create(_settings()) as _:
            pass


@respx.mock
async def test_session_expired_triggers_one_relogin() -> None:
    """First /accounts call returns 401; client transparently re-logs in and retries."""
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    accounts_route = respx.get(ACCOUNTS_URL).mock(
        side_effect=[
            httpx.Response(401, text="expired"),
            httpx.Response(200, json=ACCOUNTS),
        ]
    )

    async with CapitalClient.create(_settings()) as client:
        account = await client.get_account()

    assert account.account_id == "12345678"
    assert accounts_route.call_count == 2  # original + retry after re-login


@respx.mock
async def test_double_401_escalates_to_auth_error() -> None:
    respx.post(SESSION_URL).mock(
        return_value=httpx.Response(200, json=SESSION_BODY, headers=LOGIN_HEADERS)
    )
    respx.get(PREFS_URL).mock(return_value=httpx.Response(200, json=PREFS_OFF))
    respx.get(ACCOUNTS_URL).mock(return_value=httpx.Response(401, text="still expired"))

    with pytest.raises(CapitalAuthError):
        async with CapitalClient.create(_settings()) as client:
            await client.get_account()


async def test_create_without_credentials_raises() -> None:
    bare = Settings(_env_file=None)  # type: ignore[call-arg]
    with pytest.raises(CapitalAuthError, match="credentials not configured"):
        async with CapitalClient.create(bare) as _:
            pass
