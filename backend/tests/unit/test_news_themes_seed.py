# [review:need-review] news-themes
# summary: sanity of the seeded news themes and of the theme field rules.
"""The starter themes must be usable as seeded: searchable terms, upper-case
epic codes, a known direction hint, unique names that fit the column."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
from src.news.themes import (
    DIRECTION_HINTS,
    InvalidThemeError,
    normalize_direction_hint,
    normalize_epics,
    normalize_search_terms,
    split_search_terms,
)

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _load(filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(filename, VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SEED = _load("e1f2a3b4c5d6_news_themes.py")
CADENCE = _load("f2a3b4c5d6e7_hourly_chain_every_hour.py")


def test_seed_themes_are_usable() -> None:
    names = [t[0] for t in SEED.SEED_THEMES]
    assert len(names) == len(set(names))
    for name, description, terms, epics, hint in SEED.SEED_THEMES:
        assert 0 < len(name) <= SEED.THEME_NAME_MAX_LENGTH
        assert description.strip()
        assert split_search_terms(terms), name
        assert epics and list(epics) == normalize_epics(epics), name
        assert hint is None or hint in DIRECTION_HINTS


def test_ai_software_theme_targets_the_incumbents() -> None:
    by_name = {t[0]: t for t in SEED.SEED_THEMES}
    _, _, terms, epics, hint = by_name["AI disrupts proprietary software"]

    assert {"ADBE", "CRM", "ORCL"} <= set(epics)
    assert hint == "SELL"
    assert "open source alternative Adobe" in split_search_terms(terms)


def test_migration_chain_and_cadence() -> None:
    assert SEED.down_revision == "7b3e9c2d4f18"
    assert CADENCE.down_revision == SEED.revision
    assert CADENCE.OLD_DEFAULT_CRON == "0 */6 * * *"
    assert CADENCE.NEW_DEFAULT_CRON == "0 * * * *"


def test_field_rules() -> None:
    assert normalize_search_terms(" a ,b,, A ,c ") == "a, b, c"
    assert normalize_epics([" adbe", "ADBE", "crm", ""]) == ["ADBE", "CRM"]
    assert normalize_direction_hint(" sell ") == "SELL"
    assert normalize_direction_hint("") is None
    with pytest.raises(InvalidThemeError):
        normalize_direction_hint("HOLD")
