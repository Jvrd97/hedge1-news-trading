# [review:need-review] security-hardening
# summary: the live-mode success case now carries the live URL and the auth pair.
"""Settings dual-flag validator (ADR-0018) — live mode requires explicit confirmation."""

from __future__ import annotations

import pytest
from src.shared.config import Settings


def test_demo_mode_default_succeeds() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.capital_com_mode == "demo"
    assert s.live_trading_confirmed is False


def test_live_mode_without_confirmation_raises() -> None:
    with pytest.raises(ValueError, match="LIVE_TRADING_CONFIRMED"):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            capital_com_mode="live",
            live_trading_confirmed=False,
        )


def test_live_mode_with_confirmation_succeeds() -> None:
    s = Settings(  # type: ignore[call-arg]
        _env_file=None,
        capital_com_mode="live",
        live_trading_confirmed=True,
        capital_com_base_url="https://api-capital.backend-capital.com",
        basic_auth_user="owner",
        basic_auth_password="s3cret",
    )
    assert s.capital_com_mode == "live"
    assert s.live_trading_confirmed is True


def test_capital_com_credentials_optional() -> None:
    """Boot must not require Capital.com creds (Phase 2 still works without them)."""
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.capital_com_api_key is None
    assert s.capital_com_identifier is None
    assert s.capital_com_password is None


def test_allow_hedging_mode_defaults_false() -> None:
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    assert s.allow_hedging_mode is False
