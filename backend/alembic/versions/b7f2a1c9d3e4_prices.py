"""prices table — daily OHLC candle history

Revision ID: b7f2a1c9d3e4
Revises: 9da53960bba1
Create Date: 2026-05-15 00:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7f2a1c9d3e4"
down_revision: str | None = "9da53960bba1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prices",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("epic", sa.String(length=32), nullable=False),
        sa.Column("ts", sa.Date(), nullable=False),
        sa.Column("open", sa.Numeric(18, 4), nullable=False),
        sa.Column("high", sa.Numeric(18, 4), nullable=False),
        sa.Column("low", sa.Numeric(18, 4), nullable=False),
        sa.Column("close", sa.Numeric(18, 4), nullable=False),
        sa.Column("volume", sa.Numeric(18, 4), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("epic", "ts", name="uq_prices_epic_ts"),
    )
    op.create_index("ix_prices_epic", "prices", ["epic"])


def downgrade() -> None:
    op.drop_index("ix_prices_epic", table_name="prices")
    op.drop_table("prices")
