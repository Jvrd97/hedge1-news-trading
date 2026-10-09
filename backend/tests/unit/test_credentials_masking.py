# [review:need-review] apikeys-01
# summary: unit — masking never shows more than the tail, and the one
# stored-else-env rule resolves the way the whole system assumes it does.
"""Unit: masking and credential resolution in `src/settings/credentials.py`.

Boundary: the pure half of the module — `mask`, `merge` and `apply`. No
database: the rule that every service depends on has to be checkable without
one, which is exactly why it is a pure function taking the stored values as an
argument.

What these lock down:
  * a mask carries at most `MASK_TAIL_LENGTH` characters of the secret
  * a value no longer than the tail is not shown at all
  * an unset credential produces an empty mask and does not read as "set"
  * the stored value wins over the env value
  * an empty stored value falls through to env, which is what keeps an
    existing deployment running after the table appears
  * absent in both resolves to "", never to a `None` nobody checked for
  * `apply` puts the resolved values back on `Settings` as `SecretStr`
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr
from src.settings.credentials import (
    CREDENTIAL_NAMES,
    MASK_TAIL_LENGTH,
    CredentialName,
    apply,
    env_values,
    mask,
    merge,
)
from src.shared.config import Settings, reveal

ENV_KEY = "env-value-aaaa1111"
DB_KEY = "db-value-bbbb2222"


def _settings(**overrides: str | None) -> Settings:
    """Every credential pinned, so the machine's own `.env` cannot leak in.

    `Settings` reads `.env` from disk. Without pinning the unmentioned names to
    `None`, the "unset everywhere" cases would resolve to whatever the developer
    happens to have configured, and the test would pass or fail by accident.
    """
    fields: dict[str, SecretStr | None] = dict.fromkeys(CREDENTIAL_NAMES, None)
    fields.update(
        {
            name: (SecretStr(value) if value is not None else None)
            for name, value in overrides.items()
        }
    )
    return Settings(**fields)  # type: ignore[arg-type]  # kwargs are Settings fields by construction


def test_a_mask_shows_at_most_the_tail() -> None:
    masked = mask("sk-proj-0123456789abcdef4f2c")

    assert masked.endswith("4f2c")
    assert "0123456789" not in masked
    # Everything but the ellipsis has to come from the tail.
    assert len(masked.lstrip("…")) == MASK_TAIL_LENGTH


def test_a_short_value_is_not_shown_at_all() -> None:
    """A four-character "mask" of a four-character value reveals the value."""
    assert "abcd" not in mask("abcd")
    assert "abc" not in mask("abc")


def test_an_unset_value_masks_to_nothing() -> None:
    assert mask("") == ""


@pytest.mark.parametrize("name", CREDENTIAL_NAMES)
def test_the_stored_value_wins_over_the_environment(name: CredentialName) -> None:
    settings = _settings(**{n: ENV_KEY for n in CREDENTIAL_NAMES})

    resolved = merge({name: DB_KEY}, settings)

    assert resolved[name] == DB_KEY
    assert all(resolved[other] == ENV_KEY for other in CREDENTIAL_NAMES if other != name)


@pytest.mark.parametrize("name", CREDENTIAL_NAMES)
def test_an_empty_stored_value_falls_through_to_the_environment(
    name: CredentialName,
) -> None:
    """The compatibility promise: an untouched row leaves `.env` in charge."""
    settings = _settings(**{n: ENV_KEY for n in CREDENTIAL_NAMES})

    resolved = merge({name: ""}, settings)

    assert resolved[name] == ENV_KEY


def test_a_missing_row_resolves_entirely_from_the_environment() -> None:
    settings = _settings(**{n: ENV_KEY for n in CREDENTIAL_NAMES})

    resolved = merge({}, settings)

    assert resolved == dict.fromkeys(CREDENTIAL_NAMES, ENV_KEY)


def test_absent_in_both_places_is_an_empty_string_not_none() -> None:
    """No branch may hand a consumer `None` where a string was promised."""
    resolved = merge({}, _settings())

    assert set(resolved) == set(CREDENTIAL_NAMES)
    assert all(value == "" for value in resolved.values())


def test_apply_puts_the_resolved_values_back_on_settings() -> None:
    settings = _settings(**{n: ENV_KEY for n in CREDENTIAL_NAMES})

    applied = apply(settings, merge({"current_api_key": DB_KEY}, settings))

    assert reveal(applied.current_api_key) == DB_KEY
    assert reveal(applied.capital_com_api_key) == ENV_KEY


def test_apply_turns_an_unset_credential_into_none() -> None:
    """Consumers test `if not settings.current_api_key` — `""` must not sneak in."""
    applied = apply(_settings(), merge({}, _settings()))

    assert applied.current_api_key is None
    assert applied.capital_com_password is None


def test_apply_leaves_the_rest_of_settings_alone() -> None:
    settings = _settings(current_api_key=ENV_KEY)

    applied = apply(settings, merge({}, settings))

    assert applied.database_url == settings.database_url
    assert applied.consilium_veto_threshold == settings.consilium_veto_threshold


def test_env_values_reads_every_credential_field() -> None:
    """A renamed field must not silently resolve to "unset" for everyone."""
    settings = _settings(**{n: f"{n}-value" for n in CREDENTIAL_NAMES})

    assert env_values(settings) == {n: f"{n}-value" for n in CREDENTIAL_NAMES}
