# [review:need-review] claude-accounts
# summary: unit tests for the Claude CLI consilium seat adapter (argv, session
# reuse, transcript delta, structured output, failure paths, account failover).
"""Unit: ClaudeCLIClient — the consilium seat backed by `claude -p`.

The adapter shells out instead of talking HTTP, so these tests inject a fake
runner and assert on the argv it builds plus the envelope it parses. What they
lock down:
  * the token-minimising flag set is always present (measured 15409 -> 705
    prompt tokens; see deep-dive/services/analysis/2026-08-30-audit.md)
  * the first call opens a session with `--session-id`, later calls `--resume`
    it, so the CLI's prompt cache is reused instead of rewritten
  * a resumed call sends only the transcript delta -- resending the whole
    transcript would double the context the CLI already holds
  * `structured_output` is consumed directly (no text parsing)
  * every failure mode degrades to None/False rather than raising, so the
    moderator keeps the round-robin alive
  * cost is never charged to the CostTracker: on a claude.ai subscription
    `total_cost_usd` is list-price telemetry, not a bill
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from src.analysis.adapters.claude_accounts import ClaudeAccountPool
from src.analysis.adapters.claude_cli import ClaudeCLIClient
from src.analysis.cost_tracker import CostTracker

ROLE_PROMPT = "You are the analyst in a trading consilium."


class _FakeRunner:
    """Records argv/stdin per call and replays queued CLI results."""

    def __init__(self, results: list[tuple[int, str, str]]) -> None:
        self._results = list(results)
        self.calls: list[tuple[list[str], str]] = []
        self.envs: list[dict[str, str]] = []

    async def __call__(
        self, argv: list[str], stdin: str, env: Mapping[str, str]
    ) -> tuple[int, str, str]:
        self.calls.append((list(argv), stdin))
        self.envs.append(dict(env))
        return self._results.pop(0)

    def argv(self, idx: int) -> list[str]:
        return self.calls[idx][0]

    def stdin(self, idx: int) -> str:
        return self.calls[idx][1]


def _envelope(
    *,
    result: str = "a structural read",
    structured: dict[str, Any] | None = None,
    is_error: bool = False,
    input_tokens: int = 12,
    output_tokens: int = 34,
    cost: float = 0.0059,
) -> str:
    payload: dict[str, Any] = {
        "type": "result",
        "subtype": "success",
        "is_error": is_error,
        "result": result,
        "session_id": "ignored-by-adapter",
        "total_cost_usd": cost,
        "usage": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 6529,
        },
    }
    if structured is not None:
        payload["structured_output"] = structured
    return json.dumps(payload)


def _messages(
    transcript: str, instruction: str = "Add your next contribution."
) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": ROLE_PROMPT},
        {
            "role": "user",
            "content": (
                "Asset: GOLD\nQuote: bid=1 ask=2\n\n"
                f"Discussion so far:\n{transcript}\n\n{instruction}"
            ),
        },
    ]


def _pool(tokens: str = "") -> ClaudeAccountPool:
    return ClaudeAccountPool.from_sources(
        tokens=tokens, config_dirs=None, main_dir=Path("/nonexistent/.claude")
    )


def _client(runner: _FakeRunner) -> ClaudeCLIClient:
    return ClaudeCLIClient(model="claude-opus-4-8", runner=runner, pool=_pool())


# ── argv shape ─────────────────────────────────────────────────────────────


async def test_chat_builds_token_minimising_argv() -> None:
    runner = _FakeRunner([(0, _envelope(), "")])
    reply = await _client(runner).chat(_messages("(none)"))

    assert reply is not None
    argv = runner.argv(0)
    assert argv[0] == "claude"
    for flag in (
        "--print",
        "--disable-slash-commands",
        "--strict-mcp-config",
    ):
        assert flag in argv, f"{flag} missing -- default context would be billed"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--model") + 1] == "claude-opus-4-8"
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    # The system role becomes --system-prompt, not part of the piped prompt.
    assert argv[argv.index("--system-prompt") + 1] == ROLE_PROMPT
    # No effort configured -> the flag is absent and the CLI default applies.
    assert "--effort" not in argv


async def test_effort_is_passed_through_when_configured() -> None:
    runner = _FakeRunner([(0, _envelope(), "")])
    client = ClaudeCLIClient(model="claude-opus-4-8", effort="high", runner=runner, pool=_pool())

    assert await client.chat(_messages("(none)")) is not None
    argv = runner.argv(0)
    assert argv[argv.index("--effort") + 1] == "high"


async def test_consensus_probe_uses_its_own_session_and_keeps_the_delta() -> None:
    """The probe must not disturb the coordinator's transcript.

    Sharing one session made the probe overwrite `_last_prompt`, so the next
    coordinator turn diffed against a byte-identical string, got an empty tail,
    and fell back to resending the entire transcript into a session that
    already held it — the opposite of what the resume is for (run11-15).
    """
    runner = _FakeRunner(
        [
            (0, _envelope(), ""),
            (0, _envelope(structured={"early_stop": False}), ""),
            (0, _envelope(), ""),
        ]
    )
    client = _client(runner)
    body = "A" * 200

    await client.chat(_messages(body))
    await client.check_consensus(_messages(body + " probe"))
    await client.chat(_messages(body + " next turn"))

    chat_session = runner.argv(0)[runner.argv(0).index("--session-id") + 1]
    # The probe opened a session of its own rather than resuming the chat one.
    assert "--session-id" in runner.argv(1)
    assert runner.argv(1)[runner.argv(1).index("--session-id") + 1] != chat_session
    # The follow-up turn resumed the chat session and sent only the new tail.
    assert runner.argv(2)[runner.argv(2).index("--resume") + 1] == chat_session
    # The tail carries only the new turn plus the instruction; a fallback would
    # resend the whole rendered context.
    assert len(runner.stdin(2)) < len(runner.stdin(0)) / 2, "the delta collapsed into a full resend"


async def test_first_call_opens_a_session_and_second_resumes_it() -> None:
    runner = _FakeRunner([(0, _envelope(), ""), (0, _envelope(), "")])
    client = _client(runner)
    await client.chat(_messages("(none)"))
    await client.chat(_messages("ANALYST: first\nCRITIC: second"))

    first, second = runner.argv(0), runner.argv(1)
    assert "--session-id" in first and "--resume" not in first
    assert "--resume" in second and "--session-id" not in second
    assert second[second.index("--resume") + 1] == first[first.index("--session-id") + 1]


async def test_resumed_call_sends_only_the_transcript_delta() -> None:
    runner = _FakeRunner([(0, _envelope(), ""), (0, _envelope(), "")])
    client = _client(runner)
    await client.chat(_messages("ANALYST: first"))
    await client.chat(_messages("ANALYST: first\nCRITIC: second"))

    delta = runner.stdin(1)
    assert "CRITIC: second" in delta
    assert "ANALYST: first" not in delta, "resent context the CLI already holds"
    assert "Add your next contribution." in delta, "instruction must survive"


async def test_unrelated_prompt_falls_back_to_the_full_message() -> None:
    """A rebuilt context (new asset, reordered news) shares no prefix — the
    adapter must send everything rather than a meaningless tail."""
    runner = _FakeRunner([(0, _envelope(), ""), (0, _envelope(), "")])
    client = _client(runner)
    await client.chat(_messages("ANALYST: first"))
    await client.chat(
        [
            {"role": "system", "content": ROLE_PROMPT},
            {"role": "user", "content": "Asset: OIL\nentirely different"},
        ]
    )

    assert "entirely different" in runner.stdin(1)
    assert runner.stdin(1).startswith("Asset: OIL")


# ── parsing ────────────────────────────────────────────────────────────────


async def test_chat_reads_content_and_telemetry_from_the_envelope() -> None:
    runner = _FakeRunner(
        [(0, _envelope(result="gold looks bid", input_tokens=7, output_tokens=9), "")]
    )
    reply = await _client(runner).chat(_messages("(none)"))

    assert reply is not None
    assert reply.content == "gold looks bid"
    assert reply.model == "claude-opus-4-8"
    # 7 fresh + 6529 read from the prompt cache: the cached prefix is prompt
    # the model processed, so it belongs in tokens_in (run11-20).
    assert reply.tokens_in == 6536
    assert reply.tokens_out == 9
    assert reply.raw_response is not None


async def test_cost_is_zero_and_the_list_price_is_kept_as_telemetry() -> None:
    """On a subscription the CLI's `total_cost_usd` is a list-price estimate.
    Recording it into `llm_calls` would make the daily budget block ticks
    against spend that never happened."""
    runner = _FakeRunner([(0, _envelope(cost=0.0686), "")])
    reply = await _client(runner).chat(_messages("(none)"))

    assert reply is not None
    assert reply.cost_usd == Decimal("0")
    assert reply.raw_response is not None
    assert reply.raw_response["total_cost_usd"] == 0.0686


async def test_cost_tracker_is_never_reserved_against() -> None:
    tracker = CostTracker(budget_usd=Decimal("5"), spent_today=Decimal("0"))
    runner = _FakeRunner([(0, _envelope(), "")])
    await _client(runner).chat(_messages("(none)"), cost_tracker=tracker)

    assert await tracker.spent_usd() == Decimal("0")


async def test_final_vote_consumes_structured_output() -> None:
    runner = _FakeRunner(
        [
            (
                0,
                _envelope(
                    result="{}",
                    structured={
                        "direction": "BUY",
                        "confidence": 0.7,
                        "rationale": "momentum",
                    },
                ),
                "",
            )
        ]
    )
    vote = await _client(runner).final_vote(_messages("x"), with_prices=False)

    assert vote is not None
    assert vote.direction == "BUY"
    assert vote.confidence == Decimal("0.7")
    assert vote.rationale == "momentum"
    argv = runner.argv(0)
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert "direction" in schema["properties"]
    assert "entry_price_estimate" not in schema["properties"]


async def test_coordinator_vote_requests_the_price_schema() -> None:
    runner = _FakeRunner(
        [
            (
                0,
                _envelope(
                    result="{}",
                    structured={
                        "direction": "BUY",
                        "confidence": 0.6,
                        "rationale": "levels",
                        "entry_price_estimate": 5795,
                        "take_profit_price": 5850,
                        "stop_loss_price": 5760,
                    },
                ),
                "",
            )
        ]
    )
    vote = await _client(runner).final_vote(_messages("x"), with_prices=True)

    assert vote is not None
    assert vote.take_profit_price == Decimal("5850")
    argv = runner.argv(0)
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert "entry_price_estimate" in schema["properties"]


async def test_check_consensus_reads_the_early_stop_flag() -> None:
    runner = _FakeRunner([(0, _envelope(result="{}", structured={"early_stop": True}), "")])
    assert await _client(runner).check_consensus(_messages("x")) is True


# ── failure paths ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("returncode", "stdout"),
    [
        (1, ""),
        (0, "not json at all"),
        (0, _envelope(is_error=True)),
        (0, json.dumps({"type": "result"})),
    ],
    ids=["nonzero-exit", "unparseable", "is-error", "no-result-field"],
)
async def test_chat_fails_closed_to_none(returncode: int, stdout: str) -> None:
    runner = _FakeRunner([(returncode, stdout, "rate limit reached")])
    assert await _client(runner).chat(_messages("(none)")) is None


async def test_a_failed_call_does_not_burn_the_session() -> None:
    """A seat whose first call fails must still be able to open a session --
    otherwise one transient failure mutes it for the whole consilium."""
    runner = _FakeRunner([(1, "", "boom"), (0, _envelope(), "")])
    client = _client(runner)
    assert await client.chat(_messages("(none)")) is None
    assert await client.chat(_messages("(none)")) is not None
    assert "--session-id" in runner.argv(1)


async def test_check_consensus_fails_closed_to_keep_talking() -> None:
    runner = _FakeRunner([(1, "", "boom")])
    assert await _client(runner).check_consensus(_messages("x")) is False


async def test_final_vote_without_structured_output_returns_none() -> None:
    runner = _FakeRunner([(0, _envelope(result="I decline to answer"), "")])
    assert await _client(runner).final_vote(_messages("x"), with_prices=False) is None


# ── account ladder ─────────────────────────────────────────────────────────


_LIMIT_STDOUT = json.dumps(
    {"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1760000000"}
)


async def test_limit_on_first_account_retries_the_call_on_the_next() -> None:
    runner = _FakeRunner([(1, _LIMIT_STDOUT, ""), (0, _envelope(), "")])
    client = ClaudeCLIClient(model="sonnet", runner=runner, pool=_pool("tok-1,tok-2"))
    reply = await client.chat(_messages("(none)"))
    assert reply is not None
    assert [env["CLAUDE_CODE_OAUTH_TOKEN"] for env in runner.envs] == ["tok-1", "tok-2"]


async def test_account_switch_opens_a_fresh_session_with_the_full_prompt() -> None:
    pool = _pool("tok-1,tok-2")
    runner = _FakeRunner(
        [(0, _envelope(), ""), (1, "", "API Error: 429 Too Many Requests"), (0, _envelope(), "")]
    )
    client = ClaudeCLIClient(model="sonnet", runner=runner, pool=pool)
    await client.chat(_messages("(none)"))
    await client.chat(_messages("(none)\nANALYST: gold looks heavy"))
    assert "--resume" in runner.argv(1)
    third = runner.argv(2)
    assert "--session-id" in third and "--resume" not in third
    assert runner.stdin(2).startswith("Asset: GOLD")


async def test_every_account_limited_fails_closed() -> None:
    runner = _FakeRunner([(1, _LIMIT_STDOUT, ""), (1, _LIMIT_STDOUT, "")])
    client = ClaudeCLIClient(model="sonnet", runner=runner, pool=_pool("tok-1,tok-2"))
    assert await client.chat(_messages("(none)")) is None
    assert len(runner.calls) == 2


async def test_plain_failure_does_not_burn_the_next_account() -> None:
    runner = _FakeRunner([(1, "", "Error: model 'nope' not found")])
    client = ClaudeCLIClient(model="sonnet", runner=runner, pool=_pool("tok-1,tok-2"))
    assert await client.chat(_messages("(none)")) is None
    assert len(runner.calls) == 1


async def test_logged_out_account_hands_the_call_to_the_next() -> None:
    runner = _FakeRunner([(1, "", "Invalid API key · Please run /login"), (0, _envelope(), "")])
    pool = _pool("tok-1,tok-2")
    client = ClaudeCLIClient(model="sonnet", runner=runner, pool=pool)
    assert await client.chat(_messages("(none)")) is not None
    assert [env["CLAUDE_CODE_OAUTH_TOKEN"] for env in runner.envs] == ["tok-1", "tok-2"]


async def test_child_env_carries_no_broker_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAPITAL_COM_PASSWORD", "hunter2")
    monkeypatch.setenv("CREDENTIALS_MASTER_KEY", "k")
    runner = _FakeRunner([(0, _envelope(), "")])
    await _client(runner).chat(_messages("(none)"))
    assert "CAPITAL_COM_PASSWORD" not in runner.envs[0]
    assert "CREDENTIALS_MASTER_KEY" not in runner.envs[0]
    assert "PATH" in runner.envs[0]


async def test_chat_history_gets_role_labels() -> None:
    runner = _FakeRunner([(0, _envelope(), "")])
    await _client(runner).chat(
        [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "buy gold?"},
            {"role": "assistant", "content": "no, spread too wide"},
            {"role": "user", "content": "and now?"},
        ]
    )
    assert runner.stdin(0) == (
        "Operator: buy gold?\n\nAssistant: no, spread too wide\n\nOperator: and now?"
    )


async def test_one_shot_client_never_resumes() -> None:
    runner = _FakeRunner([(0, _envelope(), ""), (0, _envelope(), "")])
    client = ClaudeCLIClient(model="haiku", runner=runner, pool=_pool(), persist_sessions=False)
    await client.chat(_messages("(none)"))
    await client.chat(_messages("(none)"))
    assert "--resume" not in runner.argv(1)
