"""consilium_settings — runtime seat models and effort levels

Single-row table backing the settings UI. Empty on creation: the first read
seeds it from the CONSILIUM_* env values, so an untouched deployment keeps
behaving exactly as before.

Revision ID: b3c4d5e6f7a8
Revises: f9a0b1c2d3e4
Create Date: 2026-08-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3c4d5e6f7a8"
down_revision: str | None = "f9a0b1c2d3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "consilium_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("coordinator_model", sa.String(length=128), nullable=False),
        sa.Column("analyst_model", sa.String(length=128), nullable=False),
        sa.Column("critic_model", sa.String(length=128), nullable=False),
        sa.Column("coordinator_effort", sa.String(length=16), nullable=True),
        sa.Column("analyst_effort", sa.String(length=16), nullable=True),
        sa.Column("critic_effort", sa.String(length=16), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name="ck_consilium_settings_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("consilium_settings")
