# [review:need-review] security-hardening
# summary: the app-level HTTP Basic gate — constant-time credential check, a
# whitelist for liveness probes, require_auth_enabled, and a loud startup
# warning while the gate is off.
"""HTTP Basic Auth in front of every route.

`verify_basic_auth` hangs on the application itself (`web/main.py`), so it runs
before any handler and covers routes that do not exist yet. Two things shape it:

* **An empty credential pair switches the gate off.** Access is gated by the
  tailnet today (`tailscale serve`), and `make dev` configures nothing. A gate
  that had to be configured would break both, so a missing pair means "as
  before" rather than "locked".
* **A route may refuse that bargain.** `require_auth_enabled` returns 403 while
  the pair is empty. Routes that accept broker credentials use it: on an open
  deployment, a form that writes API keys hands the trading account to whoever
  reaches the address.

The password never leaves this module: it is compared and dropped, never logged,
never echoed into a response. Basic Auth transmits it base64-encoded (not
encrypted) on every request, so the deployment must terminate TLS in front.
"""

from __future__ import annotations

import base64
import logging
import secrets

from fastapi import Depends, HTTPException, Request, status

from src.shared.config import Settings, get_settings

logger = logging.getLogger(__name__)

# Paths that answer with the gate engaged. External monitors — the compose
# healthcheck, uptime probes — poll these without credentials, and a 401 there
# reads as an outage. Whole paths, not prefixes: `/api/health/llm` reports which
# models and keys are configured and stays behind the gate.
PUBLIC_PATHS: frozenset[str] = frozenset({"/api/health"})

_BASIC_SCHEME = "basic"
_REALM = "hedge1"

_NOT_AUTHENTICATED_DETAIL = "Not authenticated."
_AUTH_DISABLED_DETAIL = (
    "This endpoint requires authentication to be enabled: set BASIC_AUTH_USER "
    "and BASIC_AUTH_PASSWORD."
)


def _challenge() -> dict[str, str]:
    """The header that makes a browser and iOS Safari show their login prompt."""
    return {"WWW-Authenticate": f'Basic realm="{_REALM}"'}


def _configured_credentials(settings: Settings) -> tuple[str, str] | None:
    """The expected pair, or `None` while the gate is off.

    Both halves must be non-empty. A half-filled pair is a misconfiguration, and
    reading it as "off" is the safe direction: the alternative would accept an
    empty password as a password.
    """
    user = settings.basic_auth_user
    secret = settings.basic_auth_password
    if not user or secret is None:
        return None
    password = secret.get_secret_value()
    if not password:
        return None
    return user, password


def _presented_credentials(header: str | None) -> tuple[str, str] | None:
    """Decode an `Authorization: Basic <base64>` header, or `None` if unusable."""
    if not header:
        return None
    scheme, _, encoded = header.partition(" ")
    if scheme.lower() != _BASIC_SCHEME or not encoded:
        return None
    try:
        # binascii.Error and UnicodeDecodeError both derive from ValueError.
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except ValueError:
        return None
    user, separator, password = decoded.partition(":")
    if not separator:
        return None
    return user, password


def _credentials_match(presented: tuple[str, str], expected: tuple[str, str]) -> bool:
    """Compare both halves in constant time.

    Both digests are computed before the verdict is combined. Returning early on
    a wrong username would leak, through response time, that the username was
    the part that failed — which is why `==` is a defect here, not a style.
    """
    user_ok = secrets.compare_digest(presented[0].encode("utf-8"), expected[0].encode("utf-8"))
    password_ok = secrets.compare_digest(presented[1].encode("utf-8"), expected[1].encode("utf-8"))
    return user_ok and password_ok


async def verify_basic_auth(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    """Let the request through, or raise 401 with a Basic challenge.

    Mounted as an application-level dependency, so raising here short-circuits
    the handler for every route at once.
    """
    expected = _configured_credentials(settings)
    if expected is None:
        return
    if request.url.path in PUBLIC_PATHS:
        return
    presented = _presented_credentials(request.headers.get("Authorization"))
    if presented is None or not _credentials_match(presented, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_NOT_AUTHENTICATED_DETAIL,
            headers=_challenge(),
        )


async def require_auth_enabled(settings: Settings = Depends(get_settings)) -> None:
    """Refuse the route while the gate is off.

    A route-level dependency for handlers that must not run on an open
    deployment — the ones that read or write credentials to external accounts.
    It adds to `verify_basic_auth` rather than replacing it: with the gate on,
    the request still has to carry the credential.
    """
    if _configured_credentials(settings) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_AUTH_DISABLED_DETAIL,
        )


class LiveWithoutAuthError(RuntimeError):
    """A live trading account would be served from an unauthenticated dashboard."""


def require_auth_for_live(settings: Settings) -> None:
    """Refuse to serve a live account without the HTTP Basic gate.

    Checked at web startup only. Living in `Settings` it also ran in the
    scheduler, reconciler and CLI containers, which never receive the
    BASIC_AUTH_* pair and would crash-loop in live mode.
    """
    if settings.capital_com_mode == "live" and _configured_credentials(settings) is None:
        raise LiveWithoutAuthError(
            "CAPITAL_COM_MODE=live requires the HTTP Basic gate: set both "
            "BASIC_AUTH_USER and BASIC_AUTH_PASSWORD."
        )


def warn_if_auth_disabled(settings: Settings) -> bool:
    """Log a loud warning when the gate is off; return whether it is.

    Called once at web startup. An empty pair is still accepted for a demo
    deployment behind the tailnet (live mode refuses it, `require_auth_for_live`), but it
    must never be the quiet default nobody noticed: every mutating route —
    risk settings, the pipeline trigger, broker sync — is then open to anyone
    who reaches the port.
    """
    if _configured_credentials(settings) is not None:
        return False
    logger.warning(
        "HTTP Basic auth is OFF: every /api route, including the mutating ones, "
        "is open to anyone who reaches this address. Set BASIC_AUTH_USER and "
        "BASIC_AUTH_PASSWORD unless access is restricted at the network layer."
    )
    return True
