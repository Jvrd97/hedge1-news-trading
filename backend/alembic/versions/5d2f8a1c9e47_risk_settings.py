# [review:need-review] risk-position-pct-ui
# summary: create risk_settings, the single row holding the per-trade share of
# equity; downgrade drops it.
"""risk_settings — the per-trade share of equity, editable from the dashboard

Single-row table. Empty on creation: the first read seeds it from
`MAX_POSITION_PCT`, so a deployment that never touches the control keeps
running on the env value.

Revision ID: 5d2f8a1c9e47
Revises: d4e5f6a7b8cb
Create Date: 2026-10-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5d2f8a1c9e47"
down_revision: str | None = "d4e5f6a7b8cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SINGLETON_ID = 1


def upgrade() -> None:
    op.create_table(
        "risk_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("position_pct", sa.Numeric(precision=6, scale=4), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(f"id = {SINGLETON_ID}", name="ck_risk_settings_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("risk_settings")
