"""capital_com_epics: CHECK that leverage stays within the retail range

Leverage multiplies directly into position size, and the epics admin PATCH used
to accept any integer. The API now bounds it; this constraint makes the column
refuse an out-of-range value from any other writer too.

Existing rows are clamped into range first, otherwise the constraint could not
be added. The clamp is not reversed on downgrade: the original values were the
defect, and only the constraint is dropped.

Revision ID: 7b3e9c2d4f18
Revises: 5d2f8a1c9e47
Create Date: 2026-10-09 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "7b3e9c2d4f18"
down_revision: str | None = "5d2f8a1c9e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copies of src.shared.clients.capital_com.models: a migration must keep
# meaning what it meant on the day it was written.
_TABLE = "capital_com_epics"
_CONSTRAINT = "ck_capital_com_epics_leverage_range"
_MIN_LEVERAGE = 1
_MAX_LEVERAGE = 20


def upgrade() -> None:
    op.execute(
        f"UPDATE {_TABLE} SET leverage = {_MAX_LEVERAGE} WHERE leverage > {_MAX_LEVERAGE}"
    )
    op.execute(
        f"UPDATE {_TABLE} SET leverage = {_MIN_LEVERAGE} WHERE leverage < {_MIN_LEVERAGE}"
    )
    op.create_check_constraint(
        _CONSTRAINT,
        _TABLE,
        f"leverage IS NULL OR (leverage >= {_MIN_LEVERAGE} AND leverage <= {_MAX_LEVERAGE})",
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, _TABLE, type_="check")
