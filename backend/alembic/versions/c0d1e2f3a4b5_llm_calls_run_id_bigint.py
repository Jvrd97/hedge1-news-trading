"""llm_calls.run_id: UUID -> BigInteger FK to orchestrator_runs.id

The original column was added speculatively as UUID, but orchestrator_runs.id
is BigInteger — so the two could never be joined. The column has always been
NULL in practice, so we drop and recreate with the correct type plus an FK
and an index for per-run lookups (runs detail page in the dashboard).

Revision ID: c0d1e2f3a4b5
Revises: b8c9d0e1f2a3
Create Date: 2026-05-19 12:00:00.000000

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c0d1e2f3a4b5"
down_revision: str | None = "b8c9d0e1f2a3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("llm_calls", "run_id")
    op.add_column(
        "llm_calls",
        sa.Column("run_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_llm_calls_run_id_orchestrator_runs",
        "llm_calls",
        "orchestrator_runs",
        ["run_id"],
        ["id"],
    )
    op.create_index(
        "ix_llm_calls_run_id",
        "llm_calls",
        ["run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_llm_calls_run_id", table_name="llm_calls")
    op.drop_constraint(
        "fk_llm_calls_run_id_orchestrator_runs",
        "llm_calls",
        type_="foreignkey",
    )
    op.drop_column("llm_calls", "run_id")
    op.add_column(
        "llm_calls",
        sa.Column("run_id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=True),
    )
