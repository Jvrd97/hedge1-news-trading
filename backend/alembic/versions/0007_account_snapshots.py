"""account_snapshots table — append-only money-only ledger of broker syncs (ADR-0020).

Revision ID: 0007_account_snapshots
Revises: 0004_signals
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_account_snapshots"
down_revision: str | None = "0004_signals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "account_snapshots",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("account_id", sa.String(64), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("balance", sa.Numeric(18, 4), nullable=False),
        sa.Column("available", sa.Numeric(18, 4), nullable=False),
        sa.Column("profit_loss", sa.Numeric(18, 4), nullable=False),
        sa.Column(
            "synced_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_account_snapshots_account_id", "account_snapshots", ["account_id"])
    op.create_index(
        "ix_account_snapshots_synced_at",
        "account_snapshots",
        [sa.text("synced_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_account_snapshots_synced_at", table_name="account_snapshots")
    op.drop_index("ix_account_snapshots_account_id", table_name="account_snapshots")
    op.drop_table("account_snapshots")
