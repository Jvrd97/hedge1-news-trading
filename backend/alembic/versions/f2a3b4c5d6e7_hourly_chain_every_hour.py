# [review:need-review] news-themes
# summary: move the hourly_chain default cadence from every six hours to every
# hour, touching the row only while it still holds the old seeded default.
"""job_schedules: hourly_chain runs every hour by default

The wider news flow (themes, pagination) only pays off when the analysis keeps
up with it: a six-hour cadence let a thematic shock sit unprocessed for most of
a trading session. The row is rewritten only if it still carries the seeded
`0 */6 * * *` in UTC — an operator-chosen schedule is left alone both ways.

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-10-09 10:05:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JOB_NAME = "hourly_chain"
SEEDED_TIMEZONE = "UTC"
OLD_DEFAULT_CRON = "0 */6 * * *"
NEW_DEFAULT_CRON = "0 * * * *"

_SWAP_CRON = sa.text(
    "UPDATE job_schedules SET cron_expr = :to_cron, updated_at = now()"
    " WHERE job_name = :job AND cron_expr = :from_cron AND timezone = :tz"
)


def upgrade() -> None:
    op.get_bind().execute(
        _SWAP_CRON,
        {
            "to_cron": NEW_DEFAULT_CRON,
            "from_cron": OLD_DEFAULT_CRON,
            "job": JOB_NAME,
            "tz": SEEDED_TIMEZONE,
        },
    )


def downgrade() -> None:
    op.get_bind().execute(
        _SWAP_CRON,
        {
            "to_cron": OLD_DEFAULT_CRON,
            "from_cron": NEW_DEFAULT_CRON,
            "job": JOB_NAME,
            "tz": SEEDED_TIMEZONE,
        },
    )
