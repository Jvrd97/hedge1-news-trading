"""initial — bootstrap _meta smoke table

Revision ID: 0001_initial
Revises:
Create Date: 2026-05-13

Per ADR-0017 there is a single Alembic chain for the whole modular monolith.
Slice #1 ships only a `_meta` row that lets the foundation prove migrations
apply end-to-end before any business tables exist.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "_meta",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.execute("INSERT INTO _meta (key, value) VALUES ('schema_version', '0001_initial')")


def downgrade() -> None:
    op.drop_table("_meta")
