"""

Revision ID: 832aa699ebe0
Revises: c1d2e3f4a5b6
Create Date: 2026-05-15 11:53:54.320232

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op



revision: str = '832aa699ebe0'
down_revision: str | None = 'c1d2e3f4a5b6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "capital_com_epics",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("epic", sa.String(), nullable=False),
        sa.Column("tradeable", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("epic"),
    )


def downgrade() -> None:
    op.drop_table("capital_com_epics")
