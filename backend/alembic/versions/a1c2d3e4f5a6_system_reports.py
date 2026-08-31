# [review:need-review] selfreview-02
# summary: create system_reports and switch the seeded daily_report schedule on;
# downgrade drops the table and puts the job back to disabled.
"""system_reports — one row per reported period, and the daily job switched on

The table holds the metrics as JSONB and leaves `narrative` NULL: the LLM pass
that fills it arrives in a later slice, and a nullable column now is cheaper
than a second migration then.

The `daily_report` row in `job_schedules` was seeded disabled by d8e9f0a1b2c3
because it had no handler. This slice gives it one, so the same migration that
creates the table flips the switch — the two belong together, and enabling a
job whose table does not exist would be a broken intermediate state.

Revision ID: a1c2d3e4f5a6
Revises: d8e9f0a1b2c3
Create Date: 2026-08-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a1c2d3e4f5a6"
down_revision: str | None = "d8e9f0a1b2c3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REPORT_TYPE_MAX_LENGTH = 16
_DAILY_REPORT_JOB = "daily_report"


def upgrade() -> None:
    op.create_table(
        "system_reports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("report_type", sa.String(length=REPORT_TYPE_MAX_LENGTH), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("narrative", sa.Text(), nullable=True),
        sa.Column(
            "cost_usd", sa.Numeric(10, 6), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_system_reports_created_at", "system_reports", ["created_at"])
    op.execute(
        sa.text(
            "UPDATE job_schedules SET enabled = true, updated_at = now()"
            f" WHERE job_name = '{_DAILY_REPORT_JOB}'"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE job_schedules SET enabled = false, updated_at = now()"
            f" WHERE job_name = '{_DAILY_REPORT_JOB}'"
        )
    )
    op.drop_index("ix_system_reports_created_at", table_name="system_reports")
    op.drop_table("system_reports")
