# [review:need-review] news-themes
# summary: theme field rules shared by the repo, the API and the fetcher —
# term splitting, epic normalisation, direction hints.
"""Rules for the `news_themes` fields, independent of storage.

`search_terms` follows the `capital_com_epics.keyword` convention: Currents
treats commas inside one query as AND, so the string is split on commas and
each term becomes its own request.
"""

from __future__ import annotations

from collections.abc import Iterable

DIRECTION_HINTS: frozenset[str] = frozenset({"BUY", "SELL"})


class ThemeNotFoundError(LookupError):
    """No theme with the requested id."""


class InvalidThemeError(ValueError):
    """A theme field the system cannot use (empty name, unknown direction)."""


def split_search_terms(raw: str) -> list[str]:
    """Comma-separated query string -> distinct non-empty terms, order kept."""
    seen: set[str] = set()
    terms: list[str] = []
    for part in raw.split(","):
        term = part.strip()
        folded = term.casefold()
        if term and folded not in seen:
            seen.add(folded)
            terms.append(term)
    return terms


def normalize_search_terms(raw: str) -> str:
    """Canonical stored form: `term, term, term`."""
    return ", ".join(split_search_terms(raw))


def normalize_epics(epics: Iterable[str]) -> list[str]:
    """Upper-cased distinct epic codes, order kept. Capital.com epics are
    upper-case (`ADBE`, `OIL_CRUDE`), so a lower-case entry from the UI would
    otherwise never meet the tradeable set."""
    seen: set[str] = set()
    out: list[str] = []
    for epic in epics:
        code = epic.strip().upper()
        if code and code not in seen:
            seen.add(code)
            out.append(code)
    return out


def normalize_direction_hint(value: str | None) -> str | None:
    """`BUY`/`SELL` (any case) or None; empty means "depends on the story"."""
    if value is None or not value.strip():
        return None
    hint = value.strip().upper()
    if hint not in DIRECTION_HINTS:
        raise InvalidThemeError(
            f"direction_hint must be BUY, SELL or empty, got {value!r}"
        )
    return hint


def normalize_name(value: str) -> str:
    name = value.strip()
    if not name:
        raise InvalidThemeError("theme name must not be empty")
    return name


__all__ = [
    "DIRECTION_HINTS",
    "InvalidThemeError",
    "ThemeNotFoundError",
    "normalize_direction_hint",
    "normalize_epics",
    "normalize_name",
    "normalize_search_terms",
    "split_search_terms",
]
