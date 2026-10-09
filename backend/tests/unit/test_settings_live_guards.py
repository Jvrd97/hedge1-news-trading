# [review:need-review] security-hardening
# summary: live trading needs the HTTP Basic gate on, and CAPITAL_COM_MODE must
# agree with the broker host CAPITAL_COM_BASE_URL actually points at.
"""Settings validators that tie live trading to the deployment's real target.

`capital_com_mode` used to be decorative: nothing read it, while
`capital_com_base_url` decided where orders went. These tests pin the two
together and refuse a live deployment whose dashboard is reachable without a
password.
"""

from __future__ import annotations

from typing import Any

import pytest
from src.shared.auth import LiveWithoutAuthError, require_auth_for_live
from src.shared.config import Settings

LIVE_URL = "https://api-capital.backend-capital.com"
DEMO_URL = "https://demo-api-capital.backend-capital.com"
_AUTH: dict[str, Any] = {"basic_auth_user": "owner", "basic_auth_password": "s3cret"}


def _settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


def test_live_mode_with_live_url_confirmation_and_auth_succeeds() -> None:
    s = _settings(
        capital_com_mode="live",
        live_trading_confirmed=True,
        capital_com_base_url=LIVE_URL,
        **_AUTH,
    )
    assert s.capital_com_mode == "live"


def test_live_mode_without_basic_auth_refuses_to_start() -> None:
    s = _settings(
        capital_com_mode="live", live_trading_confirmed=True, capital_com_base_url=LIVE_URL
    )
    with pytest.raises(LiveWithoutAuthError, match="BASIC_AUTH_USER"):
        require_auth_for_live(s)


def test_live_mode_with_half_filled_auth_refuses_to_start() -> None:
    s = _settings(
        capital_com_mode="live",
        live_trading_confirmed=True,
        capital_com_base_url=LIVE_URL,
        basic_auth_user="owner",
        basic_auth_password="",
    )
    with pytest.raises(LiveWithoutAuthError, match="BASIC_AUTH_USER"):
        require_auth_for_live(s)


def test_live_settings_without_auth_still_load_for_worker_containers() -> None:
    """Scheduler and reconciler never get BASIC_AUTH_*; they must still boot in live."""
    s = _settings(
        capital_com_mode="live", live_trading_confirmed=True, capital_com_base_url=LIVE_URL
    )
    assert s.capital_com_mode == "live"


def test_live_url_in_demo_mode_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="CAPITAL_COM_MODE=live"):
        _settings(capital_com_base_url=LIVE_URL)


def test_live_url_with_trailing_slash_and_case_is_still_live() -> None:
    with pytest.raises(ValueError, match="CAPITAL_COM_MODE=live"):
        _settings(capital_com_base_url="https://API-Capital.backend-capital.com/")


def test_live_mode_against_demo_url_refuses_to_start() -> None:
    with pytest.raises(ValueError, match="CAPITAL_COM_BASE_URL"):
        _settings(
            capital_com_mode="live",
            live_trading_confirmed=True,
            capital_com_base_url=DEMO_URL,
            **_AUTH,
        )


def test_demo_mode_with_demo_url_needs_no_auth() -> None:
    s = _settings(capital_com_base_url=DEMO_URL)
    assert s.capital_com_mode == "demo"
