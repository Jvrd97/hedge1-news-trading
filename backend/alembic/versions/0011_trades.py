"""trades: one execution attempt per intent, FSM-managed via `status`

`intent_id` is UNIQUE — one trade per intent, the second idempotency layer.
No `client_request_id` column (ADR-0012 refined: Capital.com has no native
idempotency key). `closed_at` / `closed_price` stay NULL until the slice #2
WebSocket close-event listener populates them.

Revision ID: 0011_trades
Revises: 0010_trade_intents
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_trades"
down_revision: str | None = "0010_trade_intents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trades",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "intent_id",
            sa.BigInteger(),
            sa.ForeignKey("trade_intents.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("asset", sa.String(8), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("size", sa.Numeric(18, 6), nullable=False),
        sa.Column("entry_price_estimate", sa.Numeric(18, 4), nullable=False),
        sa.Column("take_profit_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("stop_loss_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("broker_deal_reference", sa.String(64), nullable=True),
        sa.Column("broker_order_id", sa.String(64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_price", sa.Numeric(18, 4), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_trades_created_at", "trades", [sa.text("created_at DESC")])


def downgrade() -> None:
    op.drop_index("ix_trades_created_at", table_name="trades")
    op.drop_table("trades")
