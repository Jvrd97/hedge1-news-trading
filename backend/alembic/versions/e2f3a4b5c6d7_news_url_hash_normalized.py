"""Re-key news.url_hash on the normalized URL

`url_hash` used to be sha256 of the raw Currents URL. The same article arrives
utm-tagged, anchored and slash-suffixed, so one story occupied three `news`
rows and the consilium pack read it as three independent confirmations
(run #11). Ingestion now hashes the canonical URL instead — see
`src/news/url_key.py`.

Without this backfill every article already stored would look new on the next
tick: its row carries a raw-URL hash, the fetcher computes a normalized one,
the pre-query misses, and the whole window is re-inserted and re-scraped.

Collisions are left alone rather than merged. When several stored rows share a
canonical URL, only the lowest id is re-keyed; the rest keep their raw hash and
stay as historical rows. They are referenced by `news_classifications`, so
deleting them would either fail on the foreign key or silently drop analysis
history — and keeping them costs nothing, because the re-keyed row is the one
future fetches now match.

The normalization is duplicated here on purpose: a migration has to keep
reproducing the hashes it wrote even after `url_key.py` changes its rules.

Revision ID: e2f3a4b5c6d7
Revises: d1e2f3a4b5c6
Create Date: 2026-08-30
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import sqlalchemy as sa
from alembic import op

revision: str = "e2f3a4b5c6d7"
down_revision: str | None = "d1e2f3a4b5c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen copy of src/news/url_key.py as of this revision.
_TRACKING_PREFIXES: tuple[str, ...] = ("utm_",)
_TRACKING_PARAMS: frozenset[str] = frozenset(
    {
        "fbclid",
        "gclid",
        "gclsrc",
        "dclid",
        "msclkid",
        "twclid",
        "yclid",
        "igshid",
        "mc_cid",
        "mc_eid",
    }
)
_DEFAULT_PORTS: dict[str, str] = {"http": "80", "https": "443"}


def _normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    default_port = _DEFAULT_PORTS.get(scheme)
    if default_port is not None and netloc.endswith(f":{default_port}"):
        netloc = netloc[: -len(default_port) - 1]
    query = urlencode(
        sorted(
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if name.lower() not in _TRACKING_PARAMS
            and not name.lower().startswith(_TRACKING_PREFIXES)
        )
    )
    return urlunsplit((scheme, netloc, parts.path.rstrip("/"), query, ""))


def _hash_url(url: str) -> str:
    return hashlib.sha256(_normalize_url(url).encode("utf-8")).hexdigest()


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, url, url_hash FROM news ORDER BY id")
    ).fetchall()

    taken: set[str] = {row.url_hash for row in rows}
    updates: list[dict[str, object]] = []
    for row in rows:
        new_hash = _hash_url(row.url)
        if new_hash == row.url_hash or new_hash in taken:
            continue
        taken.discard(row.url_hash)
        taken.add(new_hash)
        updates.append({"row_id": row.id, "new_hash": new_hash})

    if updates:
        conn.execute(
            sa.text("UPDATE news SET url_hash = :new_hash WHERE id = :row_id"),
            updates,
        )


def downgrade() -> None:
    """Restore sha256 of the raw URL for every row this revision re-keyed.

    Rows whose canonical hash collided were never touched, and rehashing their
    stored `url` reproduces exactly the value they already hold.
    """
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, url, url_hash FROM news ORDER BY id")
    ).fetchall()

    taken: set[str] = {row.url_hash for row in rows}
    updates: list[dict[str, object]] = []
    for row in rows:
        raw_hash = hashlib.sha256(row.url.encode("utf-8")).hexdigest()
        if raw_hash == row.url_hash or raw_hash in taken:
            continue
        taken.discard(row.url_hash)
        taken.add(raw_hash)
        updates.append({"row_id": row.id, "new_hash": raw_hash})

    if updates:
        conn.execute(
            sa.text("UPDATE news SET url_hash = :new_hash WHERE id = :row_id"),
            updates,
        )
