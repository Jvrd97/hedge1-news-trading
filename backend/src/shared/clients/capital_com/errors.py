"""Domain exceptions raised by CapitalClient.

`CapitalAuthError` — login failed or re-login attempt rejected (terminal).
`CapitalTransportError` — network/5xx/timeout (transient).
`IncompatibleAccountConfig` — account state forbids further operation
    (e.g. hedgingMode is on without `ALLOW_HEDGING_MODE=true`).
"""

from __future__ import annotations


class CapitalError(Exception):
    """Base for all Capital.com client errors."""


class CapitalAuthError(CapitalError):
    """401 from session or any subsequent call after re-login."""


class CapitalTransportError(CapitalError):
    """5xx, network failure, or timeout (transient — caller may retry)."""


class CapitalRejectedError(CapitalError):
    """The broker rejected an order with a business reason (4xx with a known
    reason, or a `confirms` response with `dealStatus=REJECTED`). Terminal —
    retrying the same order will not help."""


class IncompatibleAccountConfig(CapitalError):
    """Account preferences are incompatible with this app (e.g. hedging on)."""
