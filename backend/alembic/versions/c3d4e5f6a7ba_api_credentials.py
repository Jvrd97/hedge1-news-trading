# [review:need-review] apikeys-01
# summary: create api_credentials, the single row of Fernet-encrypted provider
# credentials the settings UI writes; downgrade drops it.
"""api_credentials — provider credentials entered in the UI, encrypted at rest

Single-row table behind the Credentials block of the settings page. One column
per credential, every value a Fernet token; the key that opens them lives in
`CREDENTIALS_MASTER_KEY` and never in this database.

Created empty on purpose. An empty string reads as "not stored here", so a
deployment that never opens the settings tab keeps running on its `.env`
values, and a database dump on its own tells an attacker nothing.

Revision ID: c3d4e5f6a7ba
Revises: b2c3d4e5f6a8
Create Date: 2026-08-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7ba"
down_revision: str | None = "b2c3d4e5f6a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENCRYPTED_VALUE_MAX_LENGTH = 1024
SINGLETON_ID = 1

_CREDENTIAL_COLUMNS = (
    "capital_com_api_key",
    "capital_com_password",
    "openai_api_key",
    "openrouter_api_key",
    "current_api_key",
)


def upgrade() -> None:
    op.create_table(
        "api_credentials",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        *(
            sa.Column(
                name,
                sa.String(length=ENCRYPTED_VALUE_MAX_LENGTH),
                server_default=sa.text("''"),
                nullable=False,
            )
            for name in _CREDENTIAL_COLUMNS
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(f"id = {SINGLETON_ID}", name="ck_api_credentials_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("api_credentials")
