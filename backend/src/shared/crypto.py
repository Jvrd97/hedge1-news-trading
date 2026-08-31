# [review:need-review] apikeys-01
# summary: the Fernet envelope every stored credential goes through — one
# master key from the environment, and a loud failure when it is absent.
"""Symmetric encryption for the credentials the operator types into the UI.

The API keys entered in Settings reach a table in the same database as the
trading history. A stolen dump of that database is a plausible accident; a
stolen dump *plus* the process environment is a different, much rarer one. So
the row holds ciphertext and the key that opens it lives only in
`CREDENTIALS_MASTER_KEY`.

Fernet, not a hand-rolled construction: it is authenticated (a tampered row is
refused rather than decrypted into plausible garbage), it carries its own
random IV (two identical keys do not look identical on disk), and it comes
with the `cryptography` package the project already needs no argument to add.

Three failures are named rather than left as exceptions from a third-party
package, because all three are operator mistakes with different fixes:

* `MasterKeyMissingError` — nothing configured. Generate one and set it.
* `MasterKeyInvalidError` — configured, but not a Fernet key. Regenerate.
* `DecryptionError` — configured, valid, and not the key that wrote the row.
  Restore the old key, or clear the credentials and enter them again.

No message in this module ever contains a plaintext, a ciphertext or the
master key: these strings end up in logs and in API responses.
"""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr

MASTER_KEY_ENV = "CREDENTIALS_MASTER_KEY"

_HOW_TO_GENERATE = (
    "Generate one with `uv run python -c \"from cryptography.fernet import "
    'Fernet; print(Fernet.generate_key().decode())"` and set '
    f"{MASTER_KEY_ENV} to it."
)


class MasterKeyMissingError(RuntimeError):
    """No master key configured, while a credential needs one."""

    def __init__(self) -> None:
        super().__init__(f"{MASTER_KEY_ENV} is not set. {_HOW_TO_GENERATE}")


class MasterKeyInvalidError(RuntimeError):
    """A master key is configured but is not a Fernet key."""

    def __init__(self) -> None:
        super().__init__(f"{MASTER_KEY_ENV} is not a valid Fernet key. {_HOW_TO_GENERATE}")


class DecryptionError(RuntimeError):
    """A stored credential does not open with the configured master key."""

    def __init__(self) -> None:
        super().__init__(
            "A stored credential could not be decrypted with the configured "
            f"{MASTER_KEY_ENV}: the key differs from the one that wrote the row, "
            "or the row was altered. Restore the previous key, or clear the "
            "credentials in Settings and enter them again."
        )


class SecretBox:
    """Encrypt and decrypt with one master key.

    `__slots__` keeps the Fernet instance the only attribute, so nothing else
    accumulates on an object that a traceback may render.
    """

    __slots__ = ("_fernet",)

    def __init__(self, master_key: SecretStr) -> None:
        try:
            self._fernet = Fernet(master_key.get_secret_value().encode("utf-8"))
        except (ValueError, TypeError) as exc:
            # Raised from `from exc` deliberately: the cause carries no key
            # material, only "Fernet key must be 32 url-safe base64-encoded bytes".
            raise MasterKeyInvalidError from exc

    def encrypt(self, plaintext: str) -> str:
        """Ciphertext for storage — ASCII, safe for a `String` column."""
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        """Plaintext, or `DecryptionError` — never a garbled string."""
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError) as exc:
            raise DecryptionError from exc


def open_box(master_key: SecretStr | None) -> SecretBox:
    """The box for this deployment's master key.

    An empty string counts as missing: `CREDENTIALS_MASTER_KEY=` in an env file
    is an unfinished setup, and reading it as a key would fail later and less
    clearly.
    """
    if master_key is None or not master_key.get_secret_value():
        raise MasterKeyMissingError
    return SecretBox(master_key)


def generate_master_key() -> str:
    """A fresh master key, for the operator to paste into the environment."""
    return Fernet.generate_key().decode("ascii")
