"""prompt_text columns for full LLM-call auditability

Revision ID: f9a0b1c2d3e4
Revises: e8f9a0b1c2d3
Create Date: 2026-05-19 14:00:00.000000

Adds a nullable JSONB `prompt_text` column to every table that records an
LLM exchange — `llm_calls`, `news_classifications`, `asset_synthesis`. Stores
the verbatim system + user messages array (`[{role, content}, ...]`) so
every new decision is byte-for-byte auditable. Legacy rows stay NULL; no
backfill is attempted (per issue scope).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f9a0b1c2d3e4"
down_revision: str | None = "e8f9a0b1c2d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column("prompt_text", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "news_classifications",
        sa.Column("prompt_text", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "asset_synthesis",
        sa.Column("prompt_text", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("asset_synthesis", "prompt_text")
    op.drop_column("news_classifications", "prompt_text")
    op.drop_column("llm_calls", "prompt_text")
