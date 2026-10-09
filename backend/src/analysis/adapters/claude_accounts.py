# [review:need-review] claude-accounts
# summary: ladder of Claude subscription accounts (claude-1 → claude-2 → claude-3): the
#          first account not in its limit serves a CLI call; a limit parks the account.
"""Claude account ladder for every `claude -p` call the system makes.

Each account is one claude.ai subscription. On the server it is a long-lived
token from `claude setup-token` (run once per account on a machine where that
account is logged in); on a workstation it can also be a Claude Code config
directory (`~/.claude`, `~/.claude-night`, `~/.claude-3` — the dirs
`claude-as 1/2/3` uses). Order is the order of preference: tokens first, then
directories, each in the order given.

A call that fails with a usage or rate limit parks its account until the reset
time the error names (`...limit reached|<epoch>`), else for a cooldown, and the
caller retries on the next account. Every account parked — the call fails
closed, exactly as a single exhausted account did before.

State is per process. The web, scheduler and CLI containers each learn about
a limit on their own first failed call; one wasted call per process is cheaper
than a shared store for three counters.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from src.shared.config import get_settings, reveal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

logger = logging.getLogger(__name__)

TOKEN_ENV = "CLAUDE_CODE_OAUTH_TOKEN"
CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"
DEFAULT_COOLDOWN_SECONDS = 3600
_ACCOUNT_PREFIX = "claude-"

# Why an account refused a call. Each kind parks it for a different time:
#   quota     — the subscription's usage/weekly/session limit; until the reset
#               the CLI names, else the long cooldown;
#   transient — server overload or a short request-rate 429; a minute, so one
#               burst of `overloaded_error` does not take all three accounts
#               out for an hour;
#   auth      — the token expired or the account is logged out; the long
#               cooldown, and the call moves on to the next account.
FailureKind = Literal["quota", "transient", "auth"]

TRANSIENT_COOLDOWN_SECONDS = 60

_QUOTA_RE = re.compile(
    r"usage limit|quota exceeded|insufficient_quota|limit reached|session limit"
    r"|hit your ([a-z]+ )?limit",
    re.IGNORECASE,
)
# A bare 429 only counts next to a status word: otherwise a timestamp like
# 18:03:09.429 would park an account.
_TRANSIENT_RE = re.compile(
    r"rate[ _-]?limit(ed| exceeded| reached|_error)?"
    r"|(status|http|code|error)[^0-9a-z]{0,3}(429|529)"
    r"|429 too many|too many requests|overloaded",
    re.IGNORECASE,
)
_AUTH_RE = re.compile(
    r"not logged in|please run /login|invalid api key|authentication_error"
    r"|oauth token (has )?expired|(status|http|code|error)[^0-9a-z]{0,3}401",
    re.IGNORECASE,
)
# The CLI's own --max-budget-usd stop is a per-call cap, not an account limit.
_NOT_LIMIT_RE = re.compile(r"budget limit", re.IGNORECASE)
_RESET_EPOCH_RE = re.compile(r"limit reached\|(\d{10})")
# Current CLI wording: "You've hit your weekly limit · resets 4am (Europe/Berlin)".
_RESET_CLOCK_RE = re.compile(
    r"resets\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\s*\(([^)]+)\)", re.IGNORECASE
)
_HOURS_PER_HALF_DAY = 12


def classify_failure(text: str) -> FailureKind | None:
    """Which account-level refusal CLI error output reports, if any.

    Quota wins over transient: "rate limit reached · resets 4am" is a quota.
    """
    lines = [line for line in text.splitlines() if not _NOT_LIMIT_RE.search(line)]
    joined = "\n".join(lines)
    if _QUOTA_RE.search(joined) or _RESET_CLOCK_RE.search(joined):
        return "quota"
    if _TRANSIENT_RE.search(joined):
        return "transient"
    if _AUTH_RE.search(joined):
        return "auth"
    return None


def is_limit_error(text: str) -> bool:
    """True when CLI output reports a usage, rate or quota limit."""
    return classify_failure(text) in ("quota", "transient")


def parse_reset_epoch(text: str, now: float | None = None) -> float | None:
    """Reset time the CLI names, as a unix epoch.

    Two wordings: `limit reached|<epoch>` and `resets 4am (Europe/Berlin)`. The
    second names a wall-clock time, read as its next occurrence after `now` —
    for a weekly limit that is the earliest the account can be back, so the
    first call after it either works or parks the account again.
    """
    match = _RESET_EPOCH_RE.search(text)
    if match:
        return float(match.group(1))
    clock = _RESET_CLOCK_RE.search(text)
    if clock is None:
        return None
    hour = int(clock.group(1)) % _HOURS_PER_HALF_DAY
    if clock.group(3).lower() == "pm":
        hour += _HOURS_PER_HALF_DAY
    minute = int(clock.group(2) or 0)
    try:
        zone = ZoneInfo(clock.group(4).strip())
    except ZoneInfoNotFoundError, ValueError:
        return None
    current = datetime.fromtimestamp(time.time() if now is None else now, tz=zone)
    reset = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if reset <= current:
        reset += timedelta(days=1)
    return reset.timestamp()


@dataclass(frozen=True)
class ClaudeAccount:
    """One subscription. Exactly one of `token`/`config_dir` set, or neither (inherited env)."""

    name: str
    token: str | None = None
    config_dir: str | None = None
    is_main_dir: bool = False

    def env_overrides(self) -> dict[str, str | None]:
        """Env changes for the CLI process; None means "remove from env"."""
        if self.token is not None:
            return {TOKEN_ENV: self.token, CONFIG_DIR_ENV: None}
        if self.config_dir is not None:
            # The main dir must run without CLAUDE_CONFIG_DIR: setting it, even
            # to ~/.claude, renames the keychain entry and the CLI looks logged out.
            return {CONFIG_DIR_ENV: None if self.is_main_dir else self.config_dir, TOKEN_ENV: None}
        return {}

    def apply(self, base: Mapping[str, str]) -> dict[str, str]:
        env = dict(base)
        for key, value in self.env_overrides().items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env


@dataclass(frozen=True)
class AccountStatus:
    name: str
    kind: str
    limited_until: float | None


def _split(raw: str | None) -> list[str]:
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


class ClaudeAccountPool:
    """Ordered accounts plus the time each one is parked until."""

    def __init__(
        self,
        accounts: list[ClaudeAccount],
        *,
        clock: Callable[[], float] = time.time,
        cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
    ) -> None:
        self.accounts = accounts or [ClaudeAccount(name=f"{_ACCOUNT_PREFIX}1")]
        self._clock = clock
        self._cooldown = cooldown_seconds
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_sources(
        cls,
        *,
        tokens: str | None,
        config_dirs: str | None,
        main_dir: Path,
        clock: Callable[[], float] = time.time,
        cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
    ) -> ClaudeAccountPool:
        accounts: list[ClaudeAccount] = []
        for token in _split(tokens):
            accounts.append(
                ClaudeAccount(name=f"{_ACCOUNT_PREFIX}{len(accounts) + 1}", token=token)
            )
        main = main_dir.expanduser()
        for raw_dir in _split(config_dirs):
            path = Path(raw_dir).expanduser()
            accounts.append(
                ClaudeAccount(
                    name=f"{_ACCOUNT_PREFIX}{len(accounts) + 1}",
                    config_dir=str(path),
                    is_main_dir=path == main,
                )
            )
        return cls(accounts, clock=clock, cooldown_seconds=cooldown_seconds)

    def pick(self) -> ClaudeAccount | None:
        """First account not parked, or None when every one is in its limit."""
        now = self._clock()
        with self._lock:
            for account in self.accounts:
                if self._until.get(account.name, 0.0) <= now:
                    return account
        return None

    def mark_limited(self, account: ClaudeAccount, text: str, kind: FailureKind = "quota") -> None:
        """Park `account`: until the named reset, else for the cooldown of `kind`."""
        now = self._clock()
        reset = parse_reset_epoch(text, now) if kind == "quota" else None
        cooldown = TRANSIENT_COOLDOWN_SECONDS if kind == "transient" else self._cooldown
        # A reset already behind us (clock skew, a stale message) would not park
        # the account at all; the cooldown is the floor.
        until = reset if reset is not None and reset > now else now + cooldown
        with self._lock:
            self._until[account.name] = until
        logger.warning(
            "claude account %s refused (%s) — parked until %s",
            account.name,
            kind,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(until)),
        )

    def status(self) -> list[AccountStatus]:
        now = self._clock()
        with self._lock:
            return [
                AccountStatus(
                    name=a.name,
                    kind="token" if a.token else ("config_dir" if a.config_dir else "inherited"),
                    limited_until=u
                    if (u := self._until.get(a.name)) is not None and u > now
                    else None,
                )
                for a in self.accounts
            ]


@lru_cache(maxsize=1)
def get_account_pool() -> ClaudeAccountPool:
    """Process-wide pool built from settings (CLAUDE_OAUTH_TOKENS, CLAUDE_CONFIG_DIRS)."""
    settings = get_settings()
    return ClaudeAccountPool.from_sources(
        tokens=reveal(settings.claude_oauth_tokens),
        config_dirs=settings.claude_config_dirs,
        main_dir=Path("~/.claude"),
        cooldown_seconds=settings.claude_limit_cooldown_seconds,
    )
