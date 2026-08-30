# [review:need-review] run11-06-news-dedup
# summary: normalize a news URL and hash it into the news.url_hash dedup key
"""Canonical form of a news URL, and the hash the news table keys on.

Currents serves one article under several addresses: the same page arrives
utm-tagged from a newsletter, clean from the site, and again with a `#comments`
anchor. Hashing the raw URL made each of those a separate `news` row, and the
consilium pack then counted one story as three independent confirmations
(run #11). Normalizing before hashing collapses them into one row.

Only parts of the URL that cannot address a different document are dropped:
campaign parameters, the fragment, a default port, a trailing slash, and the
case of scheme and host. Path case and every non-tracking query parameter are
identity and survive untouched.

The migration that backfills `news.url_hash` carries its own copy of this
logic on purpose — a migration must keep reproducing the hash it wrote even
after this module's rules change.
"""

from __future__ import annotations

import hashlib
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Parameters whose whole purpose is attributing a click. Prefix families
# (`utm_source`, `utm_content`, ...) are matched by prefix; the rest are
# per-network click ids.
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

# Ports the scheme implies, so `host:443` and `host` are the same origin.
_DEFAULT_PORTS: dict[str, str] = {"http": "80", "https": "443"}


def _is_tracking(name: str) -> bool:
    lowered = name.lower()
    return lowered in _TRACKING_PARAMS or lowered.startswith(_TRACKING_PREFIXES)


def _canonical_netloc(netloc: str, scheme: str) -> str:
    lowered = netloc.lower()
    default_port = _DEFAULT_PORTS.get(scheme)
    if default_port is not None and lowered.endswith(f":{default_port}"):
        return lowered[: -len(default_port) - 1]
    return lowered


def normalize_url(url: str) -> str:
    """Return the canonical form of `url`, or `url` itself if it has no host.

    Anything that is not an absolute URL (empty string, a bare title that
    slipped into the field) still needs a stable key, so it passes through
    unchanged rather than raising.
    """
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return url

    scheme = parts.scheme.lower()
    query = urlencode(
        sorted(
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if not _is_tracking(name)
        )
    )
    return urlunsplit(
        (
            scheme,
            _canonical_netloc(parts.netloc, scheme),
            parts.path.rstrip("/"),
            query,
            "",
        )
    )


def hash_url(url: str) -> str:
    """SHA-256 of the normalized URL — the value stored in `news.url_hash`."""
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()
