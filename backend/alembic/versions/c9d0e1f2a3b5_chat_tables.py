# [review:need-review] chat-memory
# summary: create chat_messages and chat_memory for the operator chat;
# downgrade drops both.
"""chat_messages and chat_memory — the operator chat and what it remembers

One thread, so no thread table. `chat_memory.source_message_id` is nulled when
the history is cleared: memory outlives the conversation that produced it.

Revision ID: c9d0e1f2a3b5
Revises: d4e5f6a7b8cb
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9d0e1f2a3b5"
down_revision: str | None = "d4e5f6a7b8cb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE_MAX_LENGTH = 16
FACT_KEY_MAX_LENGTH = 512


def upgrade() -> None:
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("role", sa.String(length=ROLE_MAX_LENGTH), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_chat_messages_role"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "chat_memory",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_key", sa.String(length=FACT_KEY_MAX_LENGTH), nullable=False),
        sa.Column("source_message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["source_message_id"], ["chat_messages.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("content_key", name="uq_chat_memory_content_key"),
    )


def downgrade() -> None:
    op.drop_table("chat_memory")
    op.drop_table("chat_messages")
