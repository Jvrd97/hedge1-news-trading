"""widen trade_intents/trades asset+direction to match signals

Revision ID: a1b2c3d4e5f6
Revises: 832aa699ebe0
Create Date: 2026-05-15 17:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "a1b2c3d4e5f6"
down_revision: str | None = "832aa699ebe0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ("trade_intents", "trades"):
        op.alter_column(
            table,
            "asset",
            existing_type=sa.String(length=8),
            type_=sa.String(length=50),
            existing_nullable=False,
        )
        op.alter_column(
            table,
            "direction",
            existing_type=sa.String(length=8),
            type_=sa.String(length=10),
            existing_nullable=False,
        )


def downgrade() -> None:
    for table in ("trade_intents", "trades"):
        op.alter_column(
            table,
            "direction",
            existing_type=sa.String(length=10),
            type_=sa.String(length=8),
            existing_nullable=False,
        )
        op.alter_column(
            table,
            "asset",
            existing_type=sa.String(length=50),
            type_=sa.String(length=8),
            existing_nullable=False,
        )
