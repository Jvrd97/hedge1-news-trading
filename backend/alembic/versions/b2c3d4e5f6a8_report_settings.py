# [review:need-review] selfreview-05
# summary: create report_settings, the single row naming the model that writes
# a report's narrative; downgrade drops it.
"""report_settings — the model that writes a report's narrative

Single-row table backing the Reports block of the settings UI. Empty on
creation: the first read seeds it from `REPORT_NARRATOR_MODEL`, so a
deployment that never opens the settings tab keeps running on the env value.

Its own table rather than a column on `consilium_settings`: the seats decide
trades and the narrator only reads what already happened, and folding one into
the other would make an unrelated redeploy a reason to touch trading config.

Revision ID: b2c3d4e5f6a8
Revises: a1c2d3e4f5a6
Create Date: 2026-08-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2c3d4e5f6a8"
down_revision: str | None = "a1c2d3e4f5a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MODEL_NAME_MAX_LENGTH = 128
SINGLETON_ID = 1


def upgrade() -> None:
    op.create_table(
        "report_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column(
            "narrator_model", sa.String(length=MODEL_NAME_MAX_LENGTH), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(f"id = {SINGLETON_ID}", name="ck_report_settings_singleton"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("report_settings")
