"""url_whitelist keys on the publisher domain, not the article URL

The rows written so far are full article URLs with block_score = 1: an
ingested article is scraped exactly once, so the counter could never reach the
`> 3` threshold and no row ever set `block_scraper`. Keyed by domain the
counter accumulates across a publisher's articles, but the URL-keyed rows can
never match a domain lookup — they are dead weight and are removed.

Revision ID: c7d8e9f0a1b2
Revises: a4b5c6d7e8f9
Create Date: 2026-08-30
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: str | None = "a4b5c6d7e8f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Only the URL-shaped rows: a domain never contains a slash.
    op.execute("DELETE FROM url_whitelist WHERE url LIKE '%/%'")


def downgrade() -> None:
    # The deleted rows carried no information worth restoring (every score
    # was 1 and no row was ever consulted), so this is intentionally a no-op.
    pass
