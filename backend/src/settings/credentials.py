# [review:need-review] apikeys-01
# summary: the one place that decides "stored value if any, otherwise the env
# value", masks a credential for display, and writes the encrypted row.
"""Where a provider credential comes from — decided once, for everybody.

Every credential now has two possible homes: the `api_credentials` row the
operator fills in from the UI, and the `.env` value the deployment started
with. The rule is one line — *the stored value if it is non-empty, otherwise
the environment* — and the reason it lives in a single module is that the
alternative rots predictably: a month of tickets later half the services read
the row and half still read `Settings`, and nobody can say which key a given
call actually used.

So consumers do not implement the rule. They ask for `resolved_settings()` (or
depend on `get_resolved_settings`) and receive an ordinary `Settings` whose
credential fields already hold the winning values. Everything downstream —
`CapitalClient.create(settings)`, `settings.openai_api_key` — keeps working
unchanged, and there is exactly one function to read to know where a key came
from.

Two other things belong here because they are the same decision seen from
different sides:

* **Masking.** Only the last `MASK_TAIL_LENGTH` characters ever leave the
  backend, and only for a value long enough that the tail is not the whole
  secret. There is no endpoint, DTO or log line that carries a full value.
* **Writing.** A blank field means "leave this one alone", never "erase it" —
  the settings form posts every field on every save, and a form that erased
  what the operator did not retype would empty the broker credentials on the
  first unrelated edit. Erasing is a separate, explicit `clear`.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal, get_args

from fastapi import Depends
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from src.settings.models import SINGLETON_ID, ApiCredentials
from src.shared.config import Settings, get_settings, reveal
from src.shared.crypto import (
    DecryptionError,
    MasterKeyInvalidError,
    MasterKeyMissingError,
    open_box,
)
from src.shared.db.session import get_session, get_sessionmaker

logger = logging.getLogger(__name__)

CredentialName = Literal[
    "capital_com_api_key",
    "capital_com_password",
    "openai_api_key",
    "openrouter_api_key",
    "current_api_key",
]

# The order the settings page renders them in: broker first, because it is the
# pair that costs money to leak.
CREDENTIAL_NAMES: tuple[CredentialName, ...] = get_args(CredentialName)

# How much of a secret may be shown so the operator can tell two keys apart.
# Four characters identify a key to the person who owns it and are useless to
# anyone else; anything longer starts being a hint.
MASK_TAIL_LENGTH = 4

# Marks the elided head. Not part of the value.
MASK_ELLIPSIS = "…"


class CredentialSource(StrEnum):
    """Which of the two homes a resolved value came from."""

    DATABASE = "database"
    ENVIRONMENT = "env"
    UNSET = "unset"


@dataclass(frozen=True, slots=True)
class CredentialStatus:
    """Everything the UI is allowed to know about one credential."""

    name: CredentialName
    is_set: bool
    mask: str
    source: CredentialSource


def mask(value: str) -> str:
    """Tail of a secret, or an empty string when there is no secret.

    A value no longer than the tail is shown as the ellipsis alone: printing a
    three-character value in full would be a mask that reveals everything, and
    such a value is a mistyped credential rather than a real one.
    """
    if not value:
        return ""
    if len(value) <= MASK_TAIL_LENGTH:
        return MASK_ELLIPSIS
    return f"{MASK_ELLIPSIS}{value[-MASK_TAIL_LENGTH:]}"


def env_values(settings: Settings) -> dict[CredentialName, str]:
    """The five credentials as the environment supplies them, unset as `""`.

    Written out rather than reached through `getattr`, so renaming a field
    fails at type-check time instead of silently resolving to "unset".
    """
    return {
        "capital_com_api_key": reveal(settings.capital_com_api_key) or "",
        "capital_com_password": reveal(settings.capital_com_password) or "",
        "openai_api_key": reveal(settings.openai_api_key) or "",
        "openrouter_api_key": reveal(settings.openrouter_api_key) or "",
        "current_api_key": reveal(settings.current_api_key) or "",
    }


def merge(
    stored: Mapping[CredentialName, str], settings: Settings
) -> dict[CredentialName, str]:
    """The rule itself: stored value if non-empty, otherwise the env value.

    Pure, so the branch that every service depends on is testable without a
    database. Absent everywhere resolves to `""`, never to `None` by accident —
    the caller sees "unset" as a value, not as a missing key.
    """
    from_env = env_values(settings)
    return {name: (stored.get(name) or from_env[name]) for name in CREDENTIAL_NAMES}


def apply(settings: Settings, values: Mapping[CredentialName, str]) -> Settings:
    """A copy of `Settings` carrying the resolved credentials.

    Returning `Settings` rather than a bag of strings is what keeps this module
    out of every consumer: `CapitalClient.create()`, the analysis service and
    the news client already take `Settings`, and they cannot tell the
    difference.
    """
    update: dict[str, SecretStr | None] = {
        name: (SecretStr(value) if value else None) for name, value in values.items()
    }
    return settings.model_copy(update=update)


def _stored_ciphertexts(row: ApiCredentials) -> dict[CredentialName, str]:
    return {
        "capital_com_api_key": row.capital_com_api_key,
        "capital_com_password": row.capital_com_password,
        "openai_api_key": row.openai_api_key,
        "openrouter_api_key": row.openrouter_api_key,
        "current_api_key": row.current_api_key,
    }


async def read_stored(
    session: AsyncSession, *, settings: Settings
) -> dict[CredentialName, str]:
    """Decrypted credentials held in the database; `{}` when there are none.

    The master key is only touched when there is ciphertext to open, so a
    deployment running entirely on `.env` never has to configure one. When
    there *is* ciphertext and no key, this raises: answering with the env
    values instead would run the pipeline on credentials the operator believes
    they replaced.
    """
    row = await session.get(ApiCredentials, SINGLETON_ID)
    if row is None:
        return {}
    ciphertexts = {n: c for n, c in _stored_ciphertexts(row).items() if c}
    if not ciphertexts:
        return {}
    box = open_box(settings.credentials_master_key)
    return {name: box.decrypt(ciphertext) for name, ciphertext in ciphertexts.items()}


async def resolved_settings(session: AsyncSession | None = None) -> Settings:
    """`Settings` with every credential resolved — the entry point consumers use.

    Pass the session you already hold; without one a short-lived session is
    opened, which is what a CLI command or a background job wants.
    """
    settings = get_settings()
    if session is not None:
        return apply(settings, merge(await read_stored(session, settings=settings), settings))
    async with get_sessionmaker()() as own_session:
        return apply(
            settings, merge(await read_stored(own_session, settings=settings), settings)
        )


async def get_resolved_settings(session: AsyncSession = Depends(get_session)) -> Settings:
    """FastAPI dependency: `Settings` with the stored credentials applied.

    Drop-in replacement for `Depends(get_settings)` on any route that ends up
    talking to a provider.
    """
    return await resolved_settings(session)


async def statuses(session: AsyncSession, *, settings: Settings) -> list[CredentialStatus]:
    """What the settings page shows: a mask and a provenance, never a value."""
    stored = await read_stored(session, settings=settings)
    from_env = env_values(settings)

    result: list[CredentialStatus] = []
    for name in CREDENTIAL_NAMES:
        if stored.get(name):
            value, source = stored[name], CredentialSource.DATABASE
        elif from_env[name]:
            value, source = from_env[name], CredentialSource.ENVIRONMENT
        else:
            value, source = "", CredentialSource.UNSET
        result.append(
            CredentialStatus(name=name, is_set=bool(value), mask=mask(value), source=source)
        )
    return result


async def store(
    session: AsyncSession,
    *,
    settings: Settings,
    values: Mapping[CredentialName, str],
    clear: Collection[CredentialName] = (),
) -> None:
    """Write the credentials the operator changed; leave the rest alone.

    A blank value in `values` is skipped, not written: the form posts all five
    fields every time, and only the ones actually retyped carry a value.
    Erasing therefore needs `clear`, which is a separate control in the UI and
    a separate field on the wire.

    Raises `ValueError` when a name is both written and cleared — that is a
    client bug, and guessing which one was meant would eventually guess wrong
    about the broker credentials.
    """
    written = {name: value for name, value in values.items() if value}
    both = sorted(set(written) & set(clear))
    if both:
        raise ValueError(f"cannot set and clear the same credential: {', '.join(both)}")
    if not written and not clear:
        return

    # Encrypt before touching the row: a missing master key must fail without
    # having half-written the table.
    encrypted: dict[CredentialName, str] = {}
    if written:
        box = open_box(settings.credentials_master_key)
        encrypted = {name: box.encrypt(value) for name, value in written.items()}

    row = await session.get(ApiCredentials, SINGLETON_ID)
    if row is None:
        row = ApiCredentials(id=SINGLETON_ID)
        session.add(row)
    for name in clear:
        setattr(row, name, "")
    for name, ciphertext in encrypted.items():
        setattr(row, name, ciphertext)
    row.updated_at = datetime.now(UTC)
    await session.commit()

    # Names only. The values are the thing this whole module exists to keep out
    # of reach, and a log file is read by more people than the database is.
    logger.info(
        "api_credentials_updated set=%s cleared=%s",
        sorted(written),
        sorted(clear),
    )


def master_key_configured(settings: Settings) -> bool:
    """Whether a master key is present — the UI warns when it is not."""
    key = settings.credentials_master_key
    return key is not None and bool(key.get_secret_value())


async def check_readable() -> None:
    """Startup check: fail the boot rather than run on the wrong credentials.

    A row full of ciphertext that this process cannot open is the dangerous
    case: every read would quietly fall through to the env values, and the
    operator would be watching a UI that says the new key is in effect.

    A database that is not up yet is a different matter and not this check's
    business — it is logged and startup continues, because every later read
    raises on its own.
    """
    try:
        await resolved_settings()
    except (MasterKeyMissingError, MasterKeyInvalidError, DecryptionError):
        raise
    except Exception as exc:
        logger.warning("credentials_startup_check_skipped error=%s", type(exc).__name__)
