# [review:need-review] apikeys-01
# summary: unit — the Fernet envelope: round trip, a foreign master key that
# cannot read the ciphertext, and loud errors for a missing or malformed key.
"""Unit: `src/shared/crypto.py` — the envelope around every stored credential.

Boundary: the module alone. No database, no settings file — a master key in,
a ciphertext out.

What these lock down:
  * a value survives encrypt → decrypt unchanged
  * the same value encrypts to a different ciphertext each time
  * a ciphertext written under one master key is unreadable under another
  * a missing or malformed master key raises an error that says what to do
  * neither the plaintext nor the master key appears in any error message
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr
from src.shared.crypto import (
    MASTER_KEY_ENV,
    DecryptionError,
    MasterKeyInvalidError,
    MasterKeyMissingError,
    generate_master_key,
    open_box,
)

SECRET = "sk-live-0123456789abcdef"


def test_a_value_survives_the_round_trip() -> None:
    box = open_box(SecretStr(generate_master_key()))

    assert box.decrypt(box.encrypt(SECRET)) == SECRET


def test_the_ciphertext_does_not_contain_the_value() -> None:
    """A dump of the table must be useless without the master key."""
    box = open_box(SecretStr(generate_master_key()))

    ciphertext = box.encrypt(SECRET)

    assert SECRET not in ciphertext
    assert "0123456789abcdef" not in ciphertext


def test_encrypting_twice_gives_two_ciphertexts() -> None:
    """Fernet carries a random IV, so equal secrets do not look equal on disk."""
    box = open_box(SecretStr(generate_master_key()))

    assert box.encrypt(SECRET) != box.encrypt(SECRET)


def test_a_foreign_master_key_cannot_decrypt() -> None:
    written = open_box(SecretStr(generate_master_key())).encrypt(SECRET)
    stranger = open_box(SecretStr(generate_master_key()))

    with pytest.raises(DecryptionError):
        stranger.decrypt(written)


def test_a_tampered_ciphertext_is_refused() -> None:
    """Fernet authenticates: a flipped character is a failure, not a garbled read."""
    box = open_box(SecretStr(generate_master_key()))
    written = box.encrypt(SECRET)
    tampered = written[:-2] + ("AA" if not written.endswith("AA") else "BB")

    with pytest.raises(DecryptionError):
        box.decrypt(tampered)


@pytest.mark.parametrize("key", [None, SecretStr("")])
def test_a_missing_master_key_is_a_named_error(key: SecretStr | None) -> None:
    """The message has to tell the operator which variable to set."""
    with pytest.raises(MasterKeyMissingError) as raised:
        open_box(key)

    assert MASTER_KEY_ENV in str(raised.value)


def test_a_malformed_master_key_is_a_named_error() -> None:
    """A hand-typed key is the common case; it must not fail as a stack trace."""
    with pytest.raises(MasterKeyInvalidError) as raised:
        open_box(SecretStr("not-a-fernet-key"))

    assert MASTER_KEY_ENV in str(raised.value)


def test_no_error_message_repeats_the_secret_or_the_key() -> None:
    """Error text ends up in logs and in API responses; it must stay clean."""
    master_key = generate_master_key()
    written = open_box(SecretStr(master_key)).encrypt(SECRET)

    with pytest.raises(DecryptionError) as raised:
        open_box(SecretStr(generate_master_key())).decrypt(written)

    message = str(raised.value)
    assert SECRET not in message
    assert master_key not in message
    assert written not in message


def test_generated_keys_differ() -> None:
    assert generate_master_key() != generate_master_key()
