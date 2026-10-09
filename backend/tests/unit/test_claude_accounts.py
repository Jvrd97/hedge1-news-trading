# [review:need-review] claude-accounts
# summary: Claude account ladder — order, limit detection, cooldown, reset, env per account.
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from src.analysis.adapters.claude_accounts import (
    TRANSIENT_COOLDOWN_SECONDS,
    ClaudeAccountPool,
    classify_failure,
    is_limit_error,
    parse_reset_epoch,
)


class _Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def test_tokens_come_first_then_config_dirs() -> None:
    pool = ClaudeAccountPool.from_sources(
        tokens="tok-a, tok-b", config_dirs="/x/.claude-night", main_dir=Path("/x/.claude")
    )
    assert [a.name for a in pool.accounts] == ["claude-1", "claude-2", "claude-3"]
    assert pool.accounts[0].env_overrides() == {
        "CLAUDE_CODE_OAUTH_TOKEN": "tok-a",
        "CLAUDE_CONFIG_DIR": None,
    }
    assert pool.accounts[2].env_overrides() == {
        "CLAUDE_CONFIG_DIR": "/x/.claude-night",
        "CLAUDE_CODE_OAUTH_TOKEN": None,
    }


def test_main_config_dir_runs_without_claude_config_dir() -> None:
    # Setting CLAUDE_CONFIG_DIR even to ~/.claude moves the keychain entry and logs the CLI out.
    pool = ClaudeAccountPool.from_sources(
        tokens=None, config_dirs="/x/.claude", main_dir=Path("/x/.claude")
    )
    assert pool.accounts[0].env_overrides() == {
        "CLAUDE_CONFIG_DIR": None,
        "CLAUDE_CODE_OAUTH_TOKEN": None,
    }


def test_no_sources_gives_one_account_on_the_inherited_env() -> None:
    pool = ClaudeAccountPool.from_sources(tokens="", config_dirs="", main_dir=Path("/x/.claude"))
    assert len(pool.accounts) == 1
    assert pool.accounts[0].env_overrides() == {}


def test_limited_account_is_skipped_until_cooldown_ends() -> None:
    clock = _Clock()
    pool = ClaudeAccountPool.from_sources(
        tokens="a,b,c", config_dirs=None, main_dir=Path("/x"), clock=clock, cooldown_seconds=600
    )
    first = pool.pick()
    assert first is not None and first.name == "claude-1"
    pool.mark_limited(first, "Claude usage limit reached")
    second = pool.pick()
    assert second is not None and second.name == "claude-2"
    clock.now += 601
    again = pool.pick()
    assert again is not None and again.name == "claude-1"


def test_every_account_limited_returns_none() -> None:
    pool = ClaudeAccountPool.from_sources(tokens="a,b", config_dirs=None, main_dir=Path("/x"))
    for account in pool.accounts:
        pool.mark_limited(account, "rate limit exceeded")
    assert pool.pick() is None
    assert [s.name for s in pool.status() if s.limited_until is not None] == [
        "claude-1",
        "claude-2",
    ]


def test_reset_epoch_in_the_message_wins_over_cooldown() -> None:
    clock = _Clock(1_760_000_000.0)
    pool = ClaudeAccountPool.from_sources(
        tokens="a", config_dirs=None, main_dir=Path("/x"), clock=clock, cooldown_seconds=10
    )
    pool.mark_limited(pool.accounts[0], "Claude AI usage limit reached|1760000500")
    clock.now = 1_760_000_100.0
    assert pool.pick() is None
    clock.now = 1_760_000_501.0
    assert pool.pick() is not None


@pytest.mark.parametrize(
    "text",
    [
        "Claude AI usage limit reached|1760000000",
        "You've hit your limit · resets 3pm",
        "API Error: 429 Too Many Requests",
        "rate_limit_error: rate limit exceeded",
        "Session limit reached",
    ],
)
def test_limit_messages_are_recognised(text: str) -> None:
    assert is_limit_error(text)


@pytest.mark.parametrize(
    "text",
    [
        "Budget limit reached ($25.01 of $25)",
        "Invalid API key · Please run /login",
        "2026-10-09 18:03:09.429 something else",
    ],
)
def test_non_limit_failures_are_not_limits(text: str) -> None:
    assert not is_limit_error(text)


def test_parse_reset_wall_clock_in_the_named_zone() -> None:
    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 10, 9, 15, 0, tzinfo=berlin).timestamp()
    text = "You've hit your weekly limit · resets 4am (Europe/Berlin)"
    assert parse_reset_epoch(text, now) == datetime(2026, 10, 10, 4, 0, tzinfo=berlin).timestamp()
    later_today = "You've hit your limit · resets 5:30pm (Europe/Berlin)"
    expected = datetime(2026, 10, 9, 17, 30, tzinfo=berlin).timestamp()
    assert parse_reset_epoch(later_today, now) == expected
    assert parse_reset_epoch("resets 4am (Not/AZone)", now) is None


def test_parse_reset_epoch() -> None:
    assert parse_reset_epoch("usage limit reached|1760000000") == 1760000000.0
    assert parse_reset_epoch("usage limit reached") is None


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("You've hit your weekly limit · resets 4am (Europe/Berlin)", "quota"),
        ("Claude AI usage limit reached|1760000000", "quota"),
        ("API Error: 529 overloaded_error", "transient"),
        ("API Error: 429 Too Many Requests", "transient"),
        ("Invalid API key · Please run /login", "auth"),
        ("OAuth token has expired", "auth"),
        ("Error: model 'nope' not found", None),
    ],
)
def test_failures_are_classified(text: str, kind: str | None) -> None:
    assert classify_failure(text) == kind


def test_transient_refusal_parks_for_a_minute_not_an_hour() -> None:
    clock = _Clock()
    pool = ClaudeAccountPool.from_sources(
        tokens="a", config_dirs=None, main_dir=Path("/x"), clock=clock, cooldown_seconds=3600
    )
    pool.mark_limited(pool.accounts[0], "API Error: 529 overloaded_error", "transient")
    assert pool.pick() is None
    clock.now += TRANSIENT_COOLDOWN_SECONDS + 1
    assert pool.pick() is not None
