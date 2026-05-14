"""Capital.com session login — pure transport, no state.

`establish_session()` posts identifier+password+API-key and returns the
(CST, X-SECURITY-TOKEN) tuple. CapitalClient owns the lifecycle.
"""

from __future__ import annotations

import logging

import httpx

from src.shared.clients.capital_com.errors import (
    CapitalAuthError,
    CapitalTransportError,
)

logger = logging.getLogger(__name__)

SESSION_PATH = "/api/v1/session"
HEADER_CST = "CST"
HEADER_SECURITY_TOKEN = "X-SECURITY-TOKEN"
HEADER_API_KEY = "X-CAP-API-KEY"


async def establish_session(
    http: httpx.AsyncClient,
    *,
    api_key: str,
    identifier: str,
    password: str,
) -> tuple[str, str]:
    """Login and return (CST, X-SECURITY-TOKEN). Raises CapitalAuthError / CapitalTransportError."""
    try:
        response = await http.post(
            SESSION_PATH,
            headers={HEADER_API_KEY: api_key},
            json={
                "identifier": identifier,
                "password": password,
                "encryptedPassword": False,
            },
        )
    except httpx.RequestError as exc:
        raise CapitalTransportError(f"Capital.com session network error: {exc}") from exc

    if response.status_code == 401:
        raise CapitalAuthError("Capital.com login rejected (401).")
    if response.status_code >= 500:
        raise CapitalTransportError(
            f"Capital.com session HTTP {response.status_code}: {response.text}"
        )
    if response.status_code >= 400:
        raise CapitalAuthError(
            f"Capital.com session HTTP {response.status_code}: {response.text}"
        )

    cst = response.headers.get(HEADER_CST)
    token = response.headers.get(HEADER_SECURITY_TOKEN)
    if not cst or not token:
        raise CapitalAuthError(
            "Capital.com session response missing CST / X-SECURITY-TOKEN headers."
        )
    logger.info("capital_com_session_established")
    return cst, token
