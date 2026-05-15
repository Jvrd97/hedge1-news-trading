"""trades: partial UNIQUE index — at most one active trade per asset

Restores the third idempotency layer (ADR-0012 refined) that was dropped when
the migration history was consolidated. A concurrent or repeated attempt to
open a second non-terminal trade on the same asset raises IntegrityError.
FAILED and closed trades are excluded from the predicate, so a new trade is
allowed once the prior one is terminal.

Revision ID: c1d2e3f4a5b6
Revises: 56ffcbce57d7
Create Date: 2026-05-15

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1d2e3f4a5b6"
down_revision: str | None = "56ffcbce57d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "trades_active_per_asset"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "trades",
        ["asset"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('PENDING', 'SENT', 'CONFIRMED') AND closed_at IS NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="trades")
