"""signals: absolute TP/SL/entry prices, quote timestamp, processed_at marker

Adds the columns the LLM now emits as absolute prices (ADR-0023) plus a
`processed_at` marker so Phase 3 can pull only unprocessed signals. All new
columns are nullable — existing signal rows keep working untouched. The
percentage columns are intentionally retained as informational metadata.

Revision ID: 0009_signals_abs_prices
Revises: 0007_account_snapshots
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_signals_abs_prices"
down_revision: str | None = "0007_account_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UNPROCESSED_INDEX = "idx_signals_unprocessed"


def upgrade() -> None:
    op.add_column(
        "signals", sa.Column("take_profit_price", sa.Numeric(18, 4), nullable=True)
    )
    op.add_column(
        "signals", sa.Column("stop_loss_price", sa.Numeric(18, 4), nullable=True)
    )
    op.add_column(
        "signals", sa.Column("entry_price_estimate", sa.Numeric(18, 4), nullable=True)
    )
    op.add_column(
        "signals", sa.Column("quote_fetched_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "signals", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        _UNPROCESSED_INDEX,
        "signals",
        ["created_at"],
        postgresql_where=sa.text("processed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(_UNPROCESSED_INDEX, table_name="signals")
    op.drop_column("signals", "processed_at")
    op.drop_column("signals", "quote_fetched_at")
    op.drop_column("signals", "entry_price_estimate")
    op.drop_column("signals", "stop_loss_price")
    op.drop_column("signals", "take_profit_price")
