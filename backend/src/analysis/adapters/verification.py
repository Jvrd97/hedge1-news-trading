# [review:need-review] apikeys-01
# summary: does this LLM provider accept this key — one cheap authenticated GET
# per provider, answering yes or no and nothing else.
"""Credential checks for the two LLM providers.

The settings page offers a "check" button next to each key, and this is what it
calls. The check is deliberately the cheapest authenticated request each
provider exposes — listing models, reading the key's own record — so pressing
the button costs nothing and generates no completion.

Inside `src/analysis/` because ADR-0013 keeps every provider URL, credential and
tariff in this package; the settings module dispatches here rather than holding
an OpenAI URL of its own.

The functions answer a yes/no question and return a bool. Nothing about the key
reaches the return value, and nothing is logged: an "invalid key" line that
quotes the key is exactly the leak the whole feature is built to avoid. A
network failure raises `httpx.HTTPError` — "cannot tell" is the caller's to
render, not something to flatten into "invalid".
"""

from __future__ import annotations

import httpx

# Both endpoints are authenticated reads with no side effect and no token cost.
_OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
_OPENROUTER_KEY_URL = "https://openrouter.ai/api/v1/key"

_PROBE_TIMEOUT_S = 10.0

# Statuses that mean "the provider read the credential and rejected it".
# Anything else is an outage or a change on their side, not a verdict.
_REJECTION_STATUSES = frozenset({401, 403})


async def _probe(url: str, api_key: str) -> bool:
    """True when the provider accepts the key, False when it rejects it."""
    async with httpx.AsyncClient(timeout=_PROBE_TIMEOUT_S) as http:
        response = await http.get(url, headers={"Authorization": f"Bearer {api_key}"})
    if response.status_code in _REJECTION_STATUSES:
        return False
    response.raise_for_status()
    return True


async def verify_openai_key(api_key: str) -> bool:
    """Ask OpenAI to list models — the cheapest call that needs a valid key."""
    return await _probe(_OPENAI_MODELS_URL, api_key)


async def verify_openrouter_key(api_key: str) -> bool:
    """Read the key's own record on OpenRouter (limits, usage). No completion."""
    return await _probe(_OPENROUTER_KEY_URL, api_key)
