"""Add llm_calls.impact — the score the relevance gate now compares against

The filter used to pass an article when `confidence >= threshold`, but
confidence measures how sure the model is of its own verdict, not how far the
news could move a price. Run #11 let a Tesla clickbait piece through at
confidence 0.85. The filter now returns a separate `impact` score and the
service gates on it; `qwen_confidence` stays as telemetry, so both columns
coexist rather than one being repurposed.

Nullable and no backfill: rows written before this migration have no impact
score and inventing one would corrupt the borderline metric that reads the
column.

Revision ID: a4b5c6d7e8f9
Revises: e2f3a4b5c6d7
Create Date: 2026-08-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "a4b5c6d7e8f9"
down_revision: str | None = "e2f3a4b5c6d7"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column("impact", sa.Numeric(5, 4), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_calls", "impact")
