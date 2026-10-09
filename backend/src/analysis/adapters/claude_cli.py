# [review:need-review] claude-accounts
# summary: consilium seat on the Claude Code CLI (`claude -p`), one session per seat; every
#          call walks the account ladder (limit → next account) and runs with a minimal env.
"""Claude CLI adapter for a consilium seat.

Fills the same seat contract as `OpenRouterClient` — `chat`, `final_vote`,
`check_consensus` — but reaches the model by spawning `claude -p` rather than
posting to an HTTP endpoint. The moderator, the aggregation rule and the
persistence layer are untouched: only the transport differs.

Three decisions here are load-bearing, all of them measured on CLI 2.1.250
(see `deep-dive/services/analysis/2026-08-30-audit.md`):

**The default Claude Code context is suppressed.** Left on, it costs 15409
prompt tokens per call; with `--system-prompt`, `--tools ""`,
`--setting-sources ""`, `--strict-mcp-config` and `--disable-slash-commands`
the same call costs 705. Every flag in `_BASE_FLAGS` is there for that reason.

**Each seat holds one CLI session.** The first call opens it with
`--session-id`, later calls `--resume` it. A resumed call reads the cached
prefix instead of rewriting it: 6529 cache-write tokens on the first turn
against a 6529-token cache read on the second — an order of magnitude apart.

**Only the transcript delta is sent on a resumed call.** The moderator rebuilds
the whole discussion into every prompt, which is right for a stateless HTTP
provider and wrong here: the CLI already holds what it was told. The adapter
diffs the current prompt against the previous one and pipes the tail.

Cost is deliberately reported as zero. On a claude.ai subscription the CLI's
`total_cost_usd` is a list-price estimate (`costBasis: "list"`), not a charge;
recording it into `llm_calls` would let a phantom spend trip the daily budget
that guards the genuinely metered OpenAI stages. The estimate is preserved
inside `raw_response` for telemetry.

**Every call walks the account ladder** (`claude_accounts`). A usage limit
parks the account and the same call is retried on the next one. A CLI session
lives in one account's history, so a switch opens a fresh session and sends
the full prompt instead of the delta.

**The child process gets a minimal env.** News text is third-party input; the
CLI runs with `--tools ""`, and on top of that it never sees the broker
password, the credentials master key or the database DSN — only PATH, HOME,
locale, proxy settings and its own account credential.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.analysis.adapters.claude_accounts import (
    ClaudeAccount,
    ClaudeAccountPool,
    FailureKind,
    classify_failure,
    get_account_pool,
)
from src.analysis.adapters.openai import (
    _CONSENSUS_JSON_SCHEMA,
    _VOTE_JSON_SCHEMA,
    _VOTE_WITH_PRICES_JSON_SCHEMA,
    _vote_from_parsed,
)
from src.analysis.consilium.schemas import ChatReply, VoteReply

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from src.analysis.cost_tracker import CostTracker

logger = logging.getLogger(__name__)

# argv shared by every invocation. Each entry suppresses a slice of the
# default Claude Code context; dropping any one of them silently restores
# part of the 15409-token prompt.
_BASE_FLAGS: tuple[str, ...] = (
    "--print",
    "--output-format",
    "json",
    "--tools",
    "",
    "--disable-slash-commands",
    "--setting-sources",
    "",
    "--strict-mcp-config",
)

# Wall-clock ceiling for one CLI invocation. Generous relative to the ~3s
# observed per turn, tight enough that a wedged process cannot stall a tick.
_CALL_TIMEOUT_SECONDS = 180.0

# Truncated stderr in the fail-closed log line — enough to see a rate-limit or
# auth message without flooding the log with a stack trace.
_STDERR_LOG_LIMIT = 500

# A delta shorter than this is treated as suspicious (whitespace-only tail from
# a re-render) and the full prompt is sent instead.
_MIN_DELTA_CHARS = 2

# A delta only makes sense when the new prompt continues the old one. Sharing
# less than this share of the previous prompt (a new asset whose header happens
# to start with the same "Asset: ") means it is a different conversation.
_MIN_SHARED_PREFIX_RATIO = 0.5


# The only parent-env names a CLI child inherits; account credentials are
# layered on top by `ClaudeAccount.apply`.
_CHILD_ENV_ALLOWLIST: tuple[str, ...] = (
    "PATH",
    "HOME",
    "USER",
    "LANG",
    "LC_ALL",
    "TMPDIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
    "SSL_CERT_FILE",
    "NODE_EXTRA_CA_CERTS",
    "DISABLE_AUTOUPDATER",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CONFIG_DIR",
)


def child_env(account: ClaudeAccount) -> dict[str, str]:
    """Env for one CLI process: the allowlisted parent names plus the account."""
    base = {k: v for k in _CHILD_ENV_ALLOWLIST if (v := os.environ.get(k)) is not None}
    return account.apply(base)


async def _spawn(argv: list[str], stdin: str, env: Mapping[str, str]) -> tuple[int, str, str]:
    """Run the CLI, feeding the prompt on stdin. Returns (rc, stdout, stderr).

    The prompt goes through stdin rather than argv so a long news pack cannot
    hit the platform's argument-length limit.
    """
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=dict(env),
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(stdin.encode()), timeout=_CALL_TIMEOUT_SECONDS
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 1, "", f"claude cli timed out after {_CALL_TIMEOUT_SECONDS}s"
    return proc.returncode or 0, out.decode(), err.decode()


def _total_input_tokens(usage: dict[str, object]) -> int:
    """Every prompt token the call consumed, cached ones included.

    The CLI reports a fresh-input count next to two cache counters, and reading
    only the first understated the prompt by three orders of magnitude: run #11
    recorded `tokens_in = 2` for turns carrying thousands of tokens. Kept
    consistent with the OpenAI adapter, where `prompt_tokens` already includes
    cache reads.
    """
    return sum(
        _safe_int(usage.get(key))
        for key in (
            "input_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    )


class ClaudeCLIClient:
    """One consilium seat driven through `claude -p`.

    Holds the seat's CLI session id, so a single instance must serve a single
    seat for the lifetime of one consilium run. `model` is the CLI's `--model`
    argument verbatim (e.g. `claude-opus-4-8`).
    """

    def __init__(
        self,
        *,
        model: str,
        effort: str | None = None,
        binary: str = "claude",
        runner: Callable[[list[str], str, Mapping[str, str]], Awaitable[tuple[int, str, str]]]
        | None = None,
        pool: ClaudeAccountPool | None = None,
        persist_sessions: bool = True,
    ) -> None:
        self._model = model
        # One-shot callers (filter, classifier, reports) have no session to
        # resume; keeping thousands of them on disk would only fill the volume.
        self._persist = persist_sessions
        self._effort = effort
        self._binary = binary
        self._run = runner if runner is not None else _spawn
        self._pool = pool if pool is not None else get_account_pool()
        # The account the sessions below live in; a switch drops them.
        self._account_name: str | None = None
        self._session_id: str | None = None
        self._last_prompt: str | None = None
        # The consensus probe gets its own session. Sharing the coordinator's
        # made the probe's prompt overwrite `_last_prompt`, so the next
        # coordinator turn diffed against a byte-identical string, produced an
        # empty tail, and fell back to resending the whole transcript into a
        # session that already held it.
        self._probe_session_id: str | None = None
        self._probe_last_prompt: str | None = None

    @property
    def model(self) -> str:
        return self._model

    # ── seat contract ──────────────────────────────────────────────────────

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> ChatReply | None:
        """Free-form consilium turn. None on any CLI failure, so the moderator
        can carry on without this seat."""
        envelope = await self._call(messages, json_schema=None)
        if envelope is None:
            return None
        content = envelope.get("result")
        if not isinstance(content, str):
            return None
        usage = envelope.get("usage") or {}
        return ChatReply(
            content=content,
            model=self._model,
            tokens_in=_total_input_tokens(usage),
            tokens_out=_safe_int(usage.get("output_tokens")),
            cost_usd=Decimal("0"),
            raw_response=envelope,
            # The logical prompt: a resumed session only receives the delta on
            # the wire, so the messages are what reconstructs the turn.
            prompt_text=messages,
        )

    async def final_vote(
        self,
        messages: list[dict[str, str]],
        *,
        with_prices: bool = False,
        cost_tracker: CostTracker | None = None,
    ) -> VoteReply | None:
        """Structured final verdict, read straight out of `structured_output`.
        Only the coordinator seat asks for prices."""
        wrapper = _VOTE_WITH_PRICES_JSON_SCHEMA if with_prices else _VOTE_JSON_SCHEMA
        envelope = await self._call(messages, json_schema=wrapper["schema"])
        if envelope is None:
            return None
        parsed = envelope.get("structured_output")
        if not isinstance(parsed, dict):
            logger.warning(
                "claude cli vote had no structured_output model=%s -- fail-closed",
                self._model,
            )
            return None
        usage = envelope.get("usage") or {}
        return _vote_from_parsed(
            parsed,
            model=self._model,
            tokens_in=_total_input_tokens(usage),
            tokens_out=_safe_int(usage.get("output_tokens")),
            cost_usd=Decimal("0"),
            raw_response=envelope,
        )

    async def structured(
        self, messages: list[dict[str, str]], schema: object
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        """One structured call: (structured_output, usage), None on any failure."""
        envelope = await self._call(messages, json_schema=schema)
        if envelope is None:
            return None
        parsed = envelope.get("structured_output")
        if not isinstance(parsed, dict):
            logger.warning(
                "claude cli call had no structured_output model=%s -- fail-closed",
                self._model,
            )
            return None
        usage = envelope.get("usage")
        return parsed, usage if isinstance(usage, dict) else {}

    async def check_consensus(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> bool:
        """Coordinator early-stop probe. False on any failure — an unreachable
        CLI must not end the discussion, only fail to shorten it."""
        envelope = await self._call(
            messages, json_schema=_CONSENSUS_JSON_SCHEMA["schema"], probe=True
        )
        if envelope is None:
            return False
        parsed = envelope.get("structured_output")
        if not isinstance(parsed, dict):
            return False
        return bool(parsed.get("early_stop", False))

    # ── internals ──────────────────────────────────────────────────────────

    def _argv(
        self,
        *,
        system_prompt: str,
        json_schema: object | None,
        resume_id: str | None,
    ) -> list[str]:
        """CLI invocation for one call. `resume_id` None opens a fresh session."""
        argv = [self._binary, *_BASE_FLAGS, "--model", self._model]
        if not self._persist:
            argv.append("--no-session-persistence")
        if self._effort:
            argv += ["--effort", self._effort]
        if system_prompt:
            argv += ["--system-prompt", system_prompt]
        if json_schema is not None:
            argv += ["--json-schema", json.dumps(json_schema)]
        if resume_id is not None:
            argv += ["--resume", resume_id]
        else:
            # Generated here rather than read back from the response so the id
            # is known even if the first call dies mid-flight.
            argv += ["--session-id", str(uuid.uuid4())]
        return argv

    async def _call(
        self,
        messages: list[dict[str, str]],
        *,
        json_schema: object | None,
        probe: bool = False,
    ) -> dict[str, Any] | None:
        """One call on the first account not in its limit; a limit moves on."""
        for _ in self._pool.accounts:
            account = self._pool.pick()
            if account is None:
                break
            if account.name != self._account_name:
                self._drop_sessions()
                self._account_name = account.name
            limited, envelope = await self._call_on(
                account, messages, json_schema=json_schema, probe=probe
            )
            if not limited:
                return envelope
        logger.warning(
            "claude cli: every account is in its limit model=%s -- fail-closed", self._model
        )
        return None

    def _remember(self, argv: list[str], user_prompt: str, *, probe: bool, resuming: bool) -> None:
        """Advance the seat's (or the probe's) session after a call that landed."""
        if probe:
            if not resuming:
                self._probe_session_id = argv[argv.index("--session-id") + 1]
            self._probe_last_prompt = user_prompt
        else:
            if not resuming:
                self._session_id = argv[argv.index("--session-id") + 1]
            self._last_prompt = user_prompt

    def _drop_sessions(self) -> None:
        self._session_id = None
        self._last_prompt = None
        self._probe_session_id = None
        self._probe_last_prompt = None

    async def _call_on(
        self,
        account: ClaudeAccount,
        messages: list[dict[str, str]],
        *,
        json_schema: object | None,
        probe: bool,
    ) -> tuple[bool, dict[str, Any] | None]:
        """(limited, envelope): envelope None on failure; limited means try the next one."""
        system_prompt, user_prompt = _split_messages(messages)
        session_id = self._probe_session_id if probe else self._session_id
        last_prompt = self._probe_last_prompt if probe else self._last_prompt
        resuming = session_id is not None
        prompt = _delta(last_prompt, user_prompt) if resuming else user_prompt

        argv = self._argv(
            system_prompt=system_prompt,
            json_schema=json_schema,
            resume_id=session_id if resuming else None,
        )

        try:
            returncode, stdout, stderr = await self._run(argv, prompt, child_env(account))
        except Exception as exc:
            logger.warning(
                "claude cli spawn failed model=%s -- fail-closed: %s",
                self._model,
                exc,
            )
            return False, None

        envelope: object = None
        if returncode == 0:
            try:
                envelope = json.loads(stdout)
            except json.JSONDecodeError:
                logger.warning("claude cli emitted non-JSON model=%s -- fail-closed", self._model)
                return False, None
        failed = returncode != 0 or not isinstance(envelope, dict) or bool(envelope.get("is_error"))
        if failed:
            kind = _failure_kind(envelope, stdout, stderr)
            if kind is not None:
                self._pool.mark_limited(account, f"{stderr}\n{stdout}", kind)
                return True, None
            # The CLI reports some failures (unknown model, not logged in) on
            # stdout, so an empty stderr alone leaves nothing to diagnose.
            logger.warning(
                "claude cli failed rc=%d account=%s model=%s -- fail-closed: %s | stdout: %s",
                returncode,
                account.name,
                self._model,
                stderr[:_STDERR_LOG_LIMIT],
                stdout[:_STDERR_LOG_LIMIT],
            )
            return False, None
        assert isinstance(envelope, dict)

        # Only a call that actually landed advances the session: a failed first
        # call must not mute this seat for the rest of the consilium.
        # A one-shot client keeps nothing: its session was never written to
        # disk, and a second call resuming it would fail.
        if self._persist:
            self._remember(argv, user_prompt, probe=probe, resuming=resuming)
        _log_cache_reuse(self._model, envelope.get("usage") or {})
        return False, envelope


_TRANSIENT_HTTP_STATUSES = frozenset({429, 529})
_AUTH_HTTP_STATUS = 401


def _failure_kind(envelope: object, stdout: str, stderr: str) -> FailureKind | None:
    """An account-level refusal (quota, transient, auth) as opposed to a call
    that failed for its own reasons (bad model name, unparseable output).

    Only error channels are read: on a failed call stdout is the CLI's error
    envelope, not model prose that might mention "rate limit" on its own.
    """
    texts = [stderr]
    status: object = None
    if isinstance(envelope, dict):
        status = envelope.get("api_error_status")
        result = envelope.get("result")
        if isinstance(result, str):
            texts.append(result)
    else:
        texts.append(stdout)
    kind = classify_failure("\n".join(texts))
    if kind is not None:
        return kind
    if status in _TRANSIENT_HTTP_STATUSES:
        return "transient"
    if status == _AUTH_HTTP_STATUS:
        return "auth"
    return None


_ROLE_LABELS = {"user": "Operator", "assistant": "Assistant"}


def _split_messages(messages: list[dict[str, str]]) -> tuple[str, str]:
    """Fold the chat-completions array into the CLI's shape: the system role
    becomes `--system-prompt`, everything else is concatenated into the piped
    prompt.

    A conversation with assistant turns (the operator chat) gets a role label
    per message; without it the model would read its own earlier replies as
    the operator's words. Single-role prompts (the pipeline) stay unlabelled.
    """
    system_parts = [m.get("content", "") for m in messages if m.get("role") == "system"]
    rest = [m for m in messages if m.get("role") != "system" and m.get("content")]
    labelled = any(m.get("role") == "assistant" for m in rest)
    user_parts = [
        f"{_ROLE_LABELS.get(m.get('role', ''), m.get('role', ''))}: {m['content']}"
        if labelled
        else m["content"]
        for m in rest
    ]
    return "\n".join(p for p in system_parts if p), "\n\n".join(
        user_parts
    ) if labelled else "\n".join(user_parts)


def _delta(previous: str | None, current: str) -> str:
    """Return the tail of `current` the CLI has not been told yet.

    The moderator re-renders `context + transcript + instruction` every turn,
    so consecutive prompts share a long common prefix and differ by the newly
    appended turns plus the trailing instruction. Sending only that tail keeps
    the resumed session from holding the transcript twice. A prompt that shares
    no meaningful prefix (new asset, reordered news) falls back to the full
    text — a meaningless tail would be worse than a redundant prompt.
    """
    if previous is None:
        return current
    limit = min(len(previous), len(current))
    common = 0
    while common < limit and previous[common] == current[common]:
        common += 1
    tail = current[common:]
    if len(tail) < _MIN_DELTA_CHARS or common < len(previous) * _MIN_SHARED_PREFIX_RATIO:
        # Worth knowing: every fallback resends a transcript the session
        # already holds, and a run full of them means the delta is broken.
        logger.info(
            "claude cli delta fallback to full prompt (common=%d, tail=%d)",
            common,
            len(tail),
        )
        return current
    return tail


def _log_cache_reuse(model: str, usage: dict[str, Any]) -> None:
    """Surface prompt-cache reuse — the single number that says whether the
    per-seat session is doing its job."""
    read = _safe_int(usage.get("cache_read_input_tokens"))
    written = _safe_int(usage.get("cache_creation_input_tokens"))
    if read or written:
        logger.info(
            "claude cli prompt cache model=%s read=%d written=%d",
            model,
            read,
            written,
        )


def _safe_int(value: object) -> int:
    """Coerce a usage field to int; an unexpected shape becomes 0 rather than
    crashing a turn over telemetry."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0
