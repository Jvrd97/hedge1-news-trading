# [review:need-review] claude-accounts
# summary: Claude CLI becomes the only LLM transport — drop the OpenAI/OpenRouter credential
# columns and move stored seat/narrator models that are not Claude onto Claude aliases.
"""claude only: drop OpenAI/OpenRouter credentials, move stored models to Claude

The consilium and report settings rows were seeded with OpenRouter slugs
(`deepseek/deepseek-v4-pro`) and OpenAI ids (`gpt-5.5`). The Claude CLI cannot
run them, so they are rewritten to Claude aliases. The code also falls back at
runtime (`claude_model`), this only makes the settings page tell the truth.

Downgrade re-adds the two credential columns empty; the old model names and
any stored ciphertext are not restored.

Revision ID: 7a1c3e5f9b20
Revises: 5d2f8a1c9e47
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7a1c3e5f9b20"
down_revision: str | None = "5d2f8a1c9e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENCRYPTED_VALUE_MAX_LENGTH = 1024
_DROPPED_COLUMNS = ("openai_api_key", "openrouter_api_key")

# Seat -> Claude alias. The coordinator writes the prices and the critic holds
# the veto, so they get the strongest model; the other two argue.
_SEAT_MODELS = {
    "coordinator_model": "opus",
    "analyst_model": "sonnet",
    "critic_model": "opus",
    "optimist_model": "sonnet",
}
_NARRATOR_MODEL = "sonnet"
_NOT_CLAUDE = (
    "lower({col}) NOT IN ('opus', 'sonnet', 'haiku', 'default', 'opusplan') "
    "AND lower({col}) NOT LIKE 'claude-%'"
)


def upgrade() -> None:
    for column in _DROPPED_COLUMNS:
        op.drop_column("api_credentials", column)
    for column, model in _SEAT_MODELS.items():
        op.execute(
            sa.text(
                f"UPDATE consilium_settings SET {column} = :model "
                f"WHERE {_NOT_CLAUDE.format(col=column)}"
            ).bindparams(model=model)
        )
    op.execute(
        sa.text(
            "UPDATE report_settings SET narrator_model = :model "
            f"WHERE {_NOT_CLAUDE.format(col='narrator_model')}"
        ).bindparams(model=_NARRATOR_MODEL)
    )


def downgrade() -> None:
    for column in _DROPPED_COLUMNS:
        op.add_column(
            "api_credentials",
            sa.Column(
                column,
                sa.String(ENCRYPTED_VALUE_MAX_LENGTH),
                nullable=False,
                server_default=sa.text("''"),
            ),
        )
