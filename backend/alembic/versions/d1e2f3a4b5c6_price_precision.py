"""Widen every stored price to Numeric(28,12)

`Numeric(18,4)` came from the equity-only first slice. Four decimals round a
sub-cent instrument to zero: BTTUSD quoted at 2.844E-7 was stored as `0.0000`
across the whole prices -> signals -> trade_intents -> trades chain, which fed
the indicators a flat zero series and the prompt a free asset.

Scale 12 holds every instrument Capital.com quotes; precision 28 leaves 16
integer digits. Widening a Numeric is a metadata-only change in Postgres for
these columns, so no table rewrite is needed.

The zeroed `prices` rows are deleted rather than kept: the value is gone, not
merely truncated, and `UNIQUE(epic, ts, resolution)` makes the next
`backfill-prices` run refill them. Downgrade narrows the columns back but
cannot bring those rows back — it is reversible in schema, not in data.

Revision ID: d1e2f3a4b5c6
Revises: c2d3e4f5a6b7
Create Date: 2026-08-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e2f3a4b5c6"
down_revision: str | None = "c2d3e4f5a6b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WIDE = sa.Numeric(28, 12)
_NARROW = sa.Numeric(18, 4)

# (table, column, nullable) for every column holding an absolute price.
_PRICE_COLUMNS: tuple[tuple[str, str, bool], ...] = (
    ("prices", "open", False),
    ("prices", "high", False),
    ("prices", "low", False),
    ("prices", "close", False),
    ("prices", "volume", True),
    ("signals", "take_profit_price", True),
    ("signals", "stop_loss_price", True),
    ("signals", "entry_price_estimate", True),
    ("trade_intents", "take_profit_price", False),
    ("trade_intents", "stop_loss_price", False),
    ("trade_intents", "entry_price_estimate", False),
    ("trades", "entry_price_estimate", False),
    ("trades", "take_profit_price", False),
    ("trades", "stop_loss_price", False),
    ("trades", "closed_price", True),
)


def upgrade() -> None:
    for table, column, nullable in _PRICE_COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=_NARROW,
            type_=_WIDE,
            existing_nullable=nullable,
        )
    # Candles that rounded to zero carry no price at all; drop them so the next
    # backfill refills the window at full precision.
    op.execute(
        sa.text("DELETE FROM prices WHERE open <= 0 OR high <= 0 OR low <= 0 OR close <= 0")
    )


def downgrade() -> None:
    for table, column, nullable in _PRICE_COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=_WIDE,
            type_=_NARROW,
            existing_nullable=nullable,
        )
