# [review:need-review] security-hardening
# summary: unit — the web app logs a loud warning at startup when the HTTP Basic gate is off.
"""Unit: `warn_if_auth_disabled` — an open dashboard is never silent."""

from __future__ import annotations

import logging

import pytest
from pydantic import SecretStr
from src.shared.auth import warn_if_auth_disabled
from src.shared.config import Settings


def _settings(user: str | None, password: str | None) -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        basic_auth_user=user,
        basic_auth_password=SecretStr(password) if password is not None else None,
    )


def test_gate_off_logs_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="src.shared.auth"):
        assert warn_if_auth_disabled(_settings(None, None)) is True
    assert any("BASIC_AUTH_USER" in r.getMessage() for r in caplog.records)


def test_gate_on_stays_quiet(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="src.shared.auth"):
        assert warn_if_auth_disabled(_settings("owner", "pw")) is False
    assert caplog.records == []
