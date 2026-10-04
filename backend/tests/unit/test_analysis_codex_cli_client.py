# [review:need-review] codex-cli-filter
# summary: unit tests for the Codex CLI adapter that runs the relevance filter
# and the stage-1 classifier on a ChatGPT subscription instead of the API.
"""Unit: CodexCLIClient — filter + classifier through `codex exec`.

The adapter shells out, so a fake runner replaces the subprocess. What the
tests lock down:
  * argv carries the isolation flags and an `--output-schema` file whose
    content is the schema the OpenAI adapter already uses (unwrapped)
  * the prompt travels on stdin, system part first
  * the JSONL event stream is parsed: last agent_message is the verdict,
    `turn.completed` carries the token usage
  * every failure mode degrades to None (fail-closed), never raises
  * cost is zero — the call is billed to the subscription, not the budget
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from src.analysis.adapters.codex_cli import CodexCLIClient

ASSETS = ("GOLD", "US500")


def _stream(verdict: dict[str, Any], *, tokens_in: int = 100, tokens_out: int = 20) -> str:
    events = [
        {"type": "thread.started", "thread_id": "t"},
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {"id": "item_0", "type": "agent_message", "text": json.dumps(verdict)},
        },
        {
            "type": "turn.completed",
            "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out},
        },
    ]
    return "\n".join(json.dumps(e) for e in events)


def _read_json(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text())  # type: ignore[no-any-return]  # json is Any


def _exists(path: str) -> bool:
    return Path(path).exists()


class _FakeRunner:
    def __init__(self, results: list[tuple[int, str, str]]) -> None:
        self._results = list(results)
        self.calls: list[tuple[list[str], str]] = []
        self.schemas: list[dict[str, Any]] = []

    async def __call__(self, argv: list[str], stdin: str) -> tuple[int, str, str]:
        self.calls.append((list(argv), stdin))
        self.schemas.append(_read_json(argv[argv.index("--output-schema") + 1]))
        return self._results.pop(0)


async def _filter(client: CodexCLIClient) -> Any:
    return await client.classify_relevance(
        "Fed cuts rates", "snippet", "full text", assets=ASSETS, labels=None
    )


async def test_filter_parses_verdict_and_zero_cost() -> None:
    runner = _FakeRunner([(0, _stream({"relevant": True, "confidence": 0.8, "impact": 0.7}), "")])
    result = await _filter(CodexCLIClient(runner=runner))

    assert result is not None
    assert result.relevant is True
    assert result.impact == 0.7
    assert result.confidence == 0.8
    assert result.prompt_tokens == 100
    assert result.completion_tokens == 20
    assert result.cost_usd == 0


async def test_filter_argv_isolates_and_passes_schema_and_prompt() -> None:
    runner = _FakeRunner([(0, _stream({"relevant": False, "confidence": 0.1, "impact": 0.0}), "")])
    await _filter(CodexCLIClient(runner=runner, effort="low"))

    argv, stdin = runner.calls[0]
    assert argv[:2] == ["codex", "exec"]
    for flag in ("--ephemeral", "--ignore-user-config", "--ignore-rules", "--json"):
        assert flag in argv
    assert argv[argv.index("-s") + 1] == "read-only"
    assert "model_reasoning_effort=low" in argv
    assert argv[-1] == "-"
    assert runner.schemas[0]["required"] == ["relevant", "confidence", "impact"]
    assert "Fed cuts rates" in stdin
    assert stdin.index("GOLD") < stdin.index("Fed cuts rates")


async def test_schema_file_is_removed_after_the_call() -> None:
    runner = _FakeRunner([(0, _stream({"relevant": True, "confidence": 1.0, "impact": 1.0}), "")])
    await _filter(CodexCLIClient(runner=runner))

    argv = runner.calls[0][0]
    assert not _exists(argv[argv.index("--output-schema") + 1])


@pytest.mark.parametrize(
    "result",
    [
        (1, "", "boom"),
        (0, "", ""),
        (0, "not json at all", ""),
        (0, json.dumps({"type": "turn.failed", "error": {"message": "x"}}), ""),
        (0, _stream({"confidence": 0.5}), ""),
    ],
)
async def test_filter_failures_are_fail_closed(result: tuple[int, str, str]) -> None:
    runner = _FakeRunner([result])
    assert await _filter(CodexCLIClient(runner=runner)) is None


async def test_classifier_accepts_asset_from_live_set() -> None:
    runner = _FakeRunner(
        [(0, _stream({"asset": "GOLD", "direction": "BUY", "confidence": 0.9}), "")]
    )
    result = await CodexCLIClient(runner=runner).classify_news(
        "Gold jumps", "snippet", assets=ASSETS, labels=None
    )

    assert result is not None
    assert result.asset == "GOLD"
    assert result.direction == "BUY"
    assert str(result.confidence) == "0.9"
    assert result.cost_usd == 0
    assert runner.schemas[0]["properties"]["asset"]["enum"] == ["GOLD", "US500", "NONE"]


async def test_classifier_rejects_asset_outside_live_set() -> None:
    runner = _FakeRunner(
        [(0, _stream({"asset": "DOGE", "direction": "BUY", "confidence": 0.9}), "")]
    )
    result = await CodexCLIClient(runner=runner).classify_news("x", "y", assets=ASSETS, labels=None)

    assert result is not None
    assert result.asset is None
    assert result.direction is None


async def test_classifier_empty_assets_and_failure_return_none() -> None:
    runner = _FakeRunner([(1, "", "boom")])
    client = CodexCLIClient(runner=runner)
    assert await client.classify_news("x", "y", assets=(), labels=None) is None
    assert runner.calls == []
    assert await client.classify_news("x", "y", assets=ASSETS, labels=None) is None
