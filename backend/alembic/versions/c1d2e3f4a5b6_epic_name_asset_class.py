"""capital_com_epics.name / .asset_class — broker instrument metadata

Prompts previously listed bare epics, so `BTTUSD` read as Bitcoin to the
classifier. Both columns are nullable: existing rows stay valid until the next
`refresh_all_epics()` walk fills them in.

Revision ID: c1d2e3f4a5b6
Revises: b3c4d5e6f7a8
Create Date: 2026-08-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "b3c4d5e6f7a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("capital_com_epics", sa.Column("name", sa.String(), nullable=True))
    op.add_column(
        "capital_com_epics", sa.Column("asset_class", sa.String(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("capital_com_epics", "asset_class")
    op.drop_column("capital_com_epics", "name")
