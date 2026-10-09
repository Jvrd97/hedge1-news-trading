# [review:need-review] security-hardening
# summary: guard that every env key the compose file passes to a backend service
# maps to a real Settings field (CLAUDE_OAUTH_TOKENS whitelisted).
"""Unit: docker-compose environment keys must exist on `Settings`.

`Settings` ignores unknown env vars, so a renamed field turns its compose entry
into a silent no-op: `QWEN_RELEVANCE_THRESHOLD` kept being passed for months
after the field became `filter_relevance_threshold`, and production quietly ran
on the default threshold. This test is the check that was missing.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from src.shared.config import Settings

# Keys consumed by the container runtime or third-party libraries rather than by
# `Settings` — legitimately absent from the model.
_NON_SETTINGS_KEYS = frozenset(
    {
        "PYTHONUNBUFFERED",
        "PYTHONPATH",
        "TZ",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_DB",
        "BACKEND_URL",
        "CLAUDE_CODE_OAUTH_TOKEN",  # read by the Claude CLI binary, not by us
        # Per-account Claude CLI tokens; the consumer lands with the multi-account
        # transport, compose provisions the variable ahead of it.
        "CLAUDE_OAUTH_TOKENS",
        "HOME",
        "RECONCILE_INTERVAL_SECONDS",  # consumed by the reconciler's shell loop
    }
)

# Services whose environment block is backend configuration.
_BACKEND_SERVICES = ("hedge1-web", "hedge1-cli", "hedge1-scheduler", "hedge1-reconciler")


def _compose() -> dict[str, object]:
    path = Path(__file__).resolve().parents[3] / "docker-compose.yml"
    with path.open() as fh:
        return yaml.safe_load(fh)  # type: ignore[no-any-return]


def test_every_compose_env_key_maps_to_a_settings_field() -> None:
    services = _compose()["services"]
    assert isinstance(services, dict)
    known = {name.upper() for name in Settings.model_fields}

    unknown: dict[str, list[str]] = {}
    for service in _BACKEND_SERVICES:
        env = services[service].get("environment") or {}
        stray = sorted(k for k in env if k not in known and k not in _NON_SETTINGS_KEYS)
        if stray:
            unknown[service] = stray

    assert not unknown, (
        f"compose passes env keys that Settings ignores silently: {unknown}. "
        "Either rename them to match the field or add them to _NON_SETTINGS_KEYS."
    )
