# [review:need-review] run11-05-asset-mention-check
# summary: term dictionary + mention check for the asset the classifier picked
"""Unit tests for the asset-mention check (run11 audit).

Run #11 had gpt-4o-mini label a Bitcoin headline as `BTTUSD` (BitTorrent).
run11-01 fixed the prompt side; this checks the observability side: the
service must be able to tell that the epic it just persisted is not named
anywhere in the article it came from.

Pure unit tests — no DB, no HTTP. The service-level assertion drives the
logging helper directly with explicit arguments.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from src.analysis.instruments import asset_is_mentioned, build_mention_terms
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig

# ── term dictionary ──────────────────────────────────────────────────────


def test_terms_carry_epic_and_broker_name() -> None:
    assert build_mention_terms("BTTUSD", "BitTorrent") == ("bttusd", "bittorrent")


def test_terms_fall_back_to_the_bare_epic_without_a_name() -> None:
    assert build_mention_terms("GOLD", None) == ("gold",)


def test_terms_split_a_multi_word_name_and_drop_generic_words() -> None:
    terms = build_mention_terms("OIL_CRUDE", "US Crude Oil Spot")
    assert "us crude oil spot" in terms
    assert "crude" in terms
    assert "oil" in terms
    # "US" is too short to carry meaning, "spot" is broker boilerplate.
    assert "us" not in terms
    assert "spot" not in terms


# ── mention check ────────────────────────────────────────────────────────


def test_bitcoin_headline_does_not_mention_bittorrent() -> None:
    """The exact run #11 misclassification."""
    terms = build_mention_terms("BTTUSD", "BitTorrent")
    assert asset_is_mentioned("Bitcoin surges past $70k on ETF inflows", terms) is False


def test_mention_requires_a_whole_word() -> None:
    terms = build_mention_terms("GOLD", "Gold")
    assert asset_is_mentioned("Goldman Sachs raises its target", terms) is False
    assert asset_is_mentioned("Gold hits a record high", terms) is True


def test_mention_is_case_insensitive() -> None:
    terms = build_mention_terms("BTTUSD", "BitTorrent")
    assert asset_is_mentioned("BITTORRENT token rallies", terms) is True


def test_no_terms_never_reports_a_mention() -> None:
    assert asset_is_mentioned("anything at all", ()) is False


# ── service logging ──────────────────────────────────────────────────────


def _make_svc(terms: dict[str, tuple[str, ...]] | None) -> AnalysisServiceImpl:
    seat = SeatConfig(model="m", effort="low")
    sessionmaker: async_sessionmaker[AsyncSession] = async_sessionmaker()
    return AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        http=httpx.AsyncClient(),
        filter_threshold=0.5,
        daily_budget_usd=Decimal("10"),
        openai_api_key=None,
        openrouter_api_key="k",
        consilium_provider="openrouter",
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(
            coordinator=seat, analyst=seat, critic=seat, optimist=seat
        ),
        veto_threshold=0.5,
        classifier_assets=("BTTUSD",),
        instrument_terms=terms,
    )


def _records(caplog: pytest.LogCaptureFixture) -> list[Any]:
    return [r for r in caplog.records if r.getMessage() == "classification_asset_unmentioned"]


def test_service_logs_when_the_chosen_asset_is_absent_from_the_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = _make_svc({"BTTUSD": ("bttusd", "bittorrent")})
    with caplog.at_level(logging.WARNING, logger="src.analysis.services"):
        svc._check_asset_mention(
            news_id=42, asset="BTTUSD", text="Bitcoin surges past $70k"
        )
    records = _records(caplog)
    assert len(records) == 1
    assert records[0].news_id == 42
    assert records[0].asset == "BTTUSD"


def test_service_stays_quiet_when_the_asset_is_named(
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = _make_svc({"BTTUSD": ("bttusd", "bittorrent")})
    with caplog.at_level(logging.WARNING, logger="src.analysis.services"):
        svc._check_asset_mention(
            news_id=42, asset="BTTUSD", text="BitTorrent token rallies"
        )
    assert _records(caplog) == []


def test_service_stays_quiet_for_an_epic_with_no_terms(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An epic loaded before the name columns existed must not produce noise."""
    svc = _make_svc({})
    with caplog.at_level(logging.WARNING, logger="src.analysis.services"):
        svc._check_asset_mention(
            news_id=42, asset="BTTUSD", text="Bitcoin surges past $70k"
        )
    assert _records(caplog) == []


def test_service_without_a_term_dictionary_does_nothing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = _make_svc(None)
    with caplog.at_level(logging.WARNING, logger="src.analysis.services"):
        svc._check_asset_mention(
            news_id=42, asset="BTTUSD", text="Bitcoin surges past $70k"
        )
    assert _records(caplog) == []
