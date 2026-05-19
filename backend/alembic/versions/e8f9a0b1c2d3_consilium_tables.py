"""consilium tables + asset_synthesis degraded + llm_calls.synthesis_id

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-05-19 12:00:00.000000

consilium-02 scaffold:
- consilium_turns: one row per LLM exchange inside a single synthesis loop
- consilium_verdicts: one row per agent's final verdict (PK = synthesis_id+agent)
- asset_synthesis.degraded / degraded_reason: surface single-agent / partial
  consilium results to the UI
- llm_calls.synthesis_id: links per-turn LLM telemetry to the synthesis run
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8f9a0b1c2d3"
down_revision: str | None = "d7e8f9a0b1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "consilium_turns",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("synthesis_id", sa.BigInteger(), nullable=False),
        sa.Column("turn_idx", sa.Integer(), nullable=False),
        sa.Column("agent", sa.String(length=32), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 6), nullable=False),
        sa.Column(
            "raw_response", sa.dialects.postgresql.JSONB(), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["synthesis_id"], ["asset_synthesis.id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint(
            "synthesis_id", "turn_idx", name="uq_consilium_turns_synthesis_turn"
        ),
    )
    op.create_index(
        "ix_consilium_turns_synthesis_id",
        "consilium_turns",
        ["synthesis_id"],
    )

    op.create_table(
        "consilium_verdicts",
        sa.Column("synthesis_id", sa.BigInteger(), nullable=False),
        sa.Column("agent", sa.String(length=32), nullable=False),
        sa.Column("direction", sa.String(length=8), nullable=True),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column(
            "has_veto",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.PrimaryKeyConstraint("synthesis_id", "agent"),
        sa.ForeignKeyConstraint(
            ["synthesis_id"], ["asset_synthesis.id"], ondelete="CASCADE"
        ),
    )

    op.add_column(
        "asset_synthesis",
        sa.Column(
            "degraded",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "asset_synthesis",
        sa.Column("degraded_reason", sa.String(length=64), nullable=True),
    )

    op.add_column(
        "llm_calls",
        sa.Column("synthesis_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_llm_calls_synthesis_id",
        "llm_calls",
        "asset_synthesis",
        ["synthesis_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_llm_calls_synthesis_id",
        "llm_calls",
        ["synthesis_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_llm_calls_synthesis_id", table_name="llm_calls")
    op.drop_constraint("fk_llm_calls_synthesis_id", "llm_calls", type_="foreignkey")
    op.drop_column("llm_calls", "synthesis_id")

    op.drop_column("asset_synthesis", "degraded_reason")
    op.drop_column("asset_synthesis", "degraded")

    op.drop_table("consilium_verdicts")
    op.drop_index(
        "ix_consilium_turns_synthesis_id", table_name="consilium_turns"
    )
    op.drop_table("consilium_turns")
