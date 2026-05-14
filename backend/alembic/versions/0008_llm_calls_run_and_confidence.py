"""llm_calls: run_id, qwen_confidence, raw_response

Additive columns for the AI stats tab (PRD-ai-stats-tab, slice 1). All three are
nullable so pre-migration rows stay valid: `run_id` is left NULL for now (slice 2
populates it), `qwen_confidence` / `raw_response` are populated going forward at
the `record_llm_call` sites inside analysis/.

Revision ID: 0008_llm_run_confidence
Revises: 0009_signals_abs_prices
Create Date: 2026-05-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_llm_run_confidence"
down_revision: str | None = "0009_signals_abs_prices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "llm_calls",
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("qwen_confidence", sa.Numeric(5, 4), nullable=True),
    )
    op.add_column(
        "llm_calls",
        sa.Column("raw_response", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("llm_calls", "raw_response")
    op.drop_column("llm_calls", "qwen_confidence")
    op.drop_column("llm_calls", "run_id")
