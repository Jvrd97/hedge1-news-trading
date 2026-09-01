"""consilium_settings: the optimist seat's model and effort

The consilium had three seats and only one of them was told it may argue for
no trade. In practice all three abstained: over runs 19-24 the table produced
72 verdicts, none of them directional and none of them a veto. The optimist is
the missing counterweight — a seat whose job is to make the case for acting,
so that standing aside is a conclusion the table reaches rather than the only
move anyone is arguing for.

Nullable with no server default, backfilled from the coordinator's model: the
single existing row must keep working, and copying a model already configured
for this deployment is the only value that cannot be wrong. The column is then
made NOT NULL, matching the three seats beside it.

Revision ID: d4e5f6a7b8cb
Revises: c3d4e5f6a7ba
Create Date: 2026-09-01 12:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8cb"
down_revision: str | None = "c3d4e5f6a7ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Matches the three seats already in the table.
_MODEL_NAME_MAX_LENGTH = 128
_EFFORT_MAX_LENGTH = 16


def upgrade() -> None:
    op.add_column(
        "consilium_settings",
        sa.Column("optimist_model", sa.String(_MODEL_NAME_MAX_LENGTH), nullable=True),
    )
    op.add_column(
        "consilium_settings",
        sa.Column("optimist_effort", sa.String(_EFFORT_MAX_LENGTH), nullable=True),
    )
    # The row exists on every deployment that has opened Settings once. Seed
    # the new seat from the coordinator so the consilium keeps starting.
    op.execute(
        "UPDATE consilium_settings "
        "SET optimist_model = coordinator_model "
        "WHERE optimist_model IS NULL"
    )
    op.alter_column("consilium_settings", "optimist_model", nullable=False)


def downgrade() -> None:
    op.drop_column("consilium_settings", "optimist_effort")
    op.drop_column("consilium_settings", "optimist_model")
