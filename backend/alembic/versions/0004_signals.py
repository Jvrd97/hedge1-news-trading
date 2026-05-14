"""signals table

Revision ID: 0004_signals
Revises: 0003_llm_calls
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_signals"
down_revision: str | None = "0003_llm_calls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "signals",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("news_id", sa.Integer(), sa.ForeignKey("news.id"), nullable=False),
        sa.Column("asset", sa.String(50), nullable=False),
        sa.Column("direction", sa.String(10), nullable=False),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=False),
        sa.Column("entry_offset_pct", sa.Numeric(8, 4), nullable=False),
        sa.Column("take_profit_pct", sa.Numeric(8, 4), nullable=False),
        sa.Column("stop_loss_pct", sa.Numeric(8, 4), nullable=False),
        sa.Column("reasoning", sa.Text(), nullable=False),
        sa.Column(
            "clamped", sa.Boolean(), nullable=False, server_default="false"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_signals_news_id", "signals", ["news_id"])
    op.create_index(
        "ix_signals_created_at", "signals", [sa.text("created_at DESC")]
    )


def downgrade() -> None:
    op.drop_index("ix_signals_created_at", table_name="signals")
    op.drop_index("ix_signals_news_id", table_name="signals")
    op.drop_table("signals")
