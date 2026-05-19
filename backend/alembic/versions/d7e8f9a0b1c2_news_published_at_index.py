"""news.published_at index for windowed reads

Revision ID: d7e8f9a0b1c2
Revises: 1919858d1c97
Create Date: 2026-05-19 00:00:00.000000

Backs the consilium-01 cadence: each orchestrator tick reads
`published_at >= prev_run.started_at AND published_at < current_run.started_at`,
which scans by `published_at` range. Without this index the query falls back
to a full table scan as the news table grows.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "d7e8f9a0b1c2"
down_revision: str | None = "1919858d1c97"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_news_published_at", "news", ["published_at"])


def downgrade() -> None:
    op.drop_index("ix_news_published_at", table_name="news")
