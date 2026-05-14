"""trade_intents: risk-approved, sized orders awaiting execution

`signal_id` is UNIQUE — one intent per signal, the first idempotency layer
(ADR-0012 refined). It is an Integer FK because `signals.id` is an Integer PK;
the issue's "UUIDv4 PK" predates the signals table being finalised as Integer.

Revision ID: 0010_trade_intents
Revises: 0008_llm_run_confidence
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_trade_intents"
down_revision: str | None = "0008_llm_run_confidence"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "trade_intents",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "signal_id",
            sa.Integer(),
            sa.ForeignKey("signals.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("asset", sa.String(8), nullable=False),
        sa.Column("direction", sa.String(8), nullable=False),
        sa.Column("size", sa.Numeric(18, 6), nullable=False),
        sa.Column("take_profit_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("stop_loss_price", sa.Numeric(18, 4), nullable=False),
        sa.Column("entry_price_estimate", sa.Numeric(18, 4), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )


def downgrade() -> None:
    op.drop_table("trade_intents")
