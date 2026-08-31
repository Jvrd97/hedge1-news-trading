# [review:need-review] selfreview-01
# summary: create job_schedules and seed the three known jobs; hourly_chain keeps
# the cron expression the scheduler used to hold in code.
"""job_schedules — the scheduler reads its cadence from the database

Seeded with the three jobs the system knows about. `hourly_chain` carries the
expression that used to be the `CRON_EXPR` constant, so an existing deployment
keeps firing at exactly the same moments. The two report jobs are seeded
disabled: their handlers arrive in later slices.

Revision ID: d8e9f0a1b2c3
Revises: c7d8e9f0a1b2
Create Date: 2026-08-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8e9f0a1b2c3"
down_revision: str | None = "c7d8e9f0a1b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_NAME_MAX_LENGTH = 64
CRON_EXPR_MAX_LENGTH = 128
TIMEZONE_MAX_LENGTH = 64

# (job_name, cron_expr, timezone, enabled)
SEED_ROWS: tuple[tuple[str, str, str, bool], ...] = (
    # Unchanged behaviour: 00/06/12/18 UTC, the consilium-01 cadence.
    ("hourly_chain", "0 */6 * * *", "UTC", True),
    # Evening summary in the operator's own zone — enabled by slice 02.
    ("daily_report", "0 20 * * *", "Europe/Berlin", False),
    # Sunday evening wrap-up — enabled by slice 07.
    ("weekly_report", "0 20 * * 0", "Europe/Berlin", False),
)


def upgrade() -> None:
    schedules = op.create_table(
        "job_schedules",
        sa.Column("job_name", sa.String(length=JOB_NAME_MAX_LENGTH), nullable=False),
        sa.Column("cron_expr", sa.String(length=CRON_EXPR_MAX_LENGTH), nullable=False),
        sa.Column("timezone", sa.String(length=TIMEZONE_MAX_LENGTH), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("job_name"),
    )
    op.bulk_insert(
        schedules,
        [
            {
                "job_name": job_name,
                "cron_expr": cron_expr,
                "timezone": timezone,
                "enabled": enabled,
                "last_run_at": None,
            }
            for job_name, cron_expr, timezone, enabled in SEED_ROWS
        ],
    )


def downgrade() -> None:
    op.drop_table("job_schedules")
