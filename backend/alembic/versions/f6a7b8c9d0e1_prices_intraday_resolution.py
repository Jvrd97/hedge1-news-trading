"""prices: add resolution column + widen ts to timestamptz

Existing Date rows backfill as 'DAY' resolution; ts becomes a UTC timestamp so
HOUR/MINUTE bars can share the table. UNIQUE replaces (epic, ts) with
(epic, ts, resolution); composite index speeds up the synthesizer's
`epic + resolution ORDER BY ts` lookup.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-05-16 14:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "prices",
        sa.Column(
            "resolution",
            sa.String(length=8),
            nullable=False,
            server_default="DAY",
        ),
    )
    op.alter_column(
        "prices",
        "ts",
        type_=sa.DateTime(timezone=True),
        postgresql_using="ts::timestamptz",
        existing_nullable=False,
    )
    op.drop_constraint("uq_prices_epic_ts", "prices", type_="unique")
    op.create_unique_constraint(
        "uq_prices_epic_ts_resolution",
        "prices",
        ["epic", "ts", "resolution"],
    )
    op.create_index(
        "ix_prices_epic_resolution_ts",
        "prices",
        ["epic", "resolution", "ts"],
    )


def downgrade() -> None:
    op.drop_index("ix_prices_epic_resolution_ts", table_name="prices")
    op.drop_constraint("uq_prices_epic_ts_resolution", "prices", type_="unique")
    op.create_unique_constraint("uq_prices_epic_ts", "prices", ["epic", "ts"])
    op.alter_column(
        "prices",
        "ts",
        type_=sa.Date(),
        postgresql_using="ts::date",
        existing_nullable=False,
    )
    op.drop_column("prices", "resolution")
