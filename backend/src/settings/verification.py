# [review:need-review] apikeys-01
# summary: the "check" button behind each credential — ask the provider whether
# it accepts the resolved value, and answer with a verdict, never a value.
"""Does the provider accept the credential we would actually use?

The settings page shows a mask and a provenance, which tells the operator that
*something* is stored — not that it works. A key pasted with a trailing space
looks identical to a good one until the next tick fails four hours later. This
module closes that gap: one button, one cheap authenticated call, one verdict.

Two rules shape everything here.

**The value is never in the answer.** The result carries a boolean and a phrase
from a fixed vocabulary. Provider response bodies are not forwarded — Capital.com
and OpenRouter both echo request context into their error envelopes, and a
"detail" field that pastes an upstream body is how a key ends up in a browser
tab and in a support screenshot.

**"Rejected" and "could not ask" are different answers.** A provider outage is
not an invalid key, and reporting it as one sends the operator off to rotate a
credential that was fine. `Verdict` keeps the three states apart.

Dispatch, not implementation: each provider's check lives with the module that
owns that provider (ADR-0003/0013). This file only decides which one to call and
which value to hand it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import httpx

from src.analysis.api import verify_openai_key, verify_openrouter_key
from src.news.api import verify_currents_key
from src.settings.credentials import CredentialName, env_values
from src.shared.clients.capital_com import (
    CapitalAuthError,
    CapitalClient,
    CapitalTransportError,
    IncompatibleAccountConfig,
)
from src.shared.config import Settings


class Verdict(StrEnum):
    """The three honest outcomes of asking a provider about a credential."""

    VALID = "valid"
    INVALID = "invalid"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class VerificationResult:
    """A verdict plus a fixed phrase. Never carries the credential."""

    name: CredentialName
    verdict: Verdict
    detail: str


_NOT_CONFIGURED = "No value is configured, so there is nothing to check."
_ACCEPTED = "The provider accepted the credential."
_REJECTED = "The provider rejected the credential."
_UNREACHABLE = "Could not reach the provider — this says nothing about the credential."
_BROKER_ACCOUNT_REFUSED = (
    "Login succeeded; the account itself is refused by this deployment "
    "(hedging mode). The credential is valid."
)

# The broker credential is a triple, not a single value: either half of the
# pair is meaningless without the login identifier, so both names run the same
# check and report on it together.
_BROKER_NAMES: frozenset[CredentialName] = frozenset(
    {"capital_com_api_key", "capital_com_password"}
)


async def verify(name: CredentialName, settings: Settings) -> VerificationResult:
    """Ask the provider about the value this deployment would actually use.

    `settings` must already be resolved (`credentials.resolved_settings`), so
    the check is run against the same value the next tick will send — checking
    the env value while the row holds another one would be theatre.
    """
    if name in _BROKER_NAMES:
        return await _verify_broker(name, settings)

    value = env_values(settings)[name]
    if not value:
        return VerificationResult(name, Verdict.UNKNOWN, _NOT_CONFIGURED)

    try:
        accepted = await _ask_provider(name, value)
    except httpx.HTTPError:
        # Deliberately not logged with the exception: httpx renders the request
        # in its message, and for Currents the key rides in a header.
        return VerificationResult(name, Verdict.UNKNOWN, _UNREACHABLE)
    return _verdict(name, accepted)


async def _ask_provider(name: CredentialName, value: str) -> bool:
    if name == "openai_api_key":
        return await verify_openai_key(value)
    if name == "openrouter_api_key":
        return await verify_openrouter_key(value)
    return await verify_currents_key(value)


async def _verify_broker(name: CredentialName, settings: Settings) -> VerificationResult:
    """Open a Capital.com session and close it again.

    Login is the only check the broker offers, and it is the same call the
    pipeline makes, so a pass here means the pipeline will get in too.
    `IncompatibleAccountConfig` is raised *after* a successful login and is a
    verdict about the account, not the credential.
    """
    pair = env_values(settings)
    if not pair[name] or settings.capital_com_identifier is None:
        return VerificationResult(name, Verdict.UNKNOWN, _NOT_CONFIGURED)

    try:
        async with CapitalClient.create(settings):
            pass
    except IncompatibleAccountConfig:
        return VerificationResult(name, Verdict.VALID, _BROKER_ACCOUNT_REFUSED)
    except CapitalAuthError:
        return VerificationResult(name, Verdict.INVALID, _REJECTED)
    except (CapitalTransportError, httpx.HTTPError):
        return VerificationResult(name, Verdict.UNKNOWN, _UNREACHABLE)
    return VerificationResult(name, Verdict.VALID, _ACCEPTED)


def _verdict(name: CredentialName, accepted: bool) -> VerificationResult:
    if accepted:
        return VerificationResult(name, Verdict.VALID, _ACCEPTED)
    return VerificationResult(name, Verdict.INVALID, _REJECTED)
