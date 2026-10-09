# [review:need-review] claude-accounts news-themes
# summary: the Claude CLI filter/classifier — themes reach the prompt, structured verdicts
#          parse, the hallucination guard holds, a failed call fails closed.
from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from src.analysis.adapters.claude_accounts import ClaudeAccountPool
from src.analysis.adapters.claude_cli_filter import ClaudeCLIFilterClient
from src.analysis.themes import ThemePrompt

_THEME = ThemePrompt(
    name="AI disrupts proprietary software",
    description="AI rewrites of paid suites pressure incumbents",
    basket=("ADBE", "CRM"),
    direction_hint="SELL",
)


class _Runner:
    def __init__(self, structured: dict[str, Any] | None, rc: int = 0) -> None:
        self._structured = structured
        self._rc = rc
        self.argv: list[str] = []
        self.stdin = ""

    async def __call__(
        self, argv: list[str], stdin: str, env: Mapping[str, str]
    ) -> tuple[int, str, str]:
        self.argv, self.stdin = argv, stdin
        body: dict[str, Any] = {"type": "result", "is_error": False, "result": "{}"}
        if self._structured is not None:
            body["structured_output"] = self._structured
        body["usage"] = {"input_tokens": 3, "output_tokens": 4}
        return self._rc, json.dumps(body), ""


def _client(runner: _Runner) -> ClaudeCLIFilterClient:
    pool = ClaudeAccountPool.from_sources(tokens="t", config_dirs=None, main_dir=Path("/x"))
    return ClaudeCLIFilterClient(model="haiku", runner=runner, pool=pool)


def _system_prompt(argv: list[str]) -> str:
    return argv[argv.index("--system-prompt") + 1]


async def test_filter_prompt_carries_the_theme_and_runs_without_session() -> None:
    runner = _Runner({"relevant": True, "confidence": 0.8, "impact": 0.7})
    result = await _client(runner).classify_relevance(
        "Rust rewrite of the Adobe suite",
        "",
        "body",
        assets=("ADBE", "CRM"),
        themes=(_THEME,),
    )
    assert result is not None and result.relevant and result.impact == 0.7
    assert "AI disrupts proprietary software" in _system_prompt(runner.argv)
    assert "--no-session-persistence" in runner.argv
    assert result.cost_usd == Decimal("0")


async def test_classifier_rejects_an_asset_outside_the_tradeable_set() -> None:
    runner = _Runner({"asset": "MSFT", "direction": "SELL", "confidence": 0.7})
    result = await _client(runner).classify_news("t", "s", assets=("ADBE",), themes=(_THEME,))
    assert result is not None and result.asset is None
    assert result.model == "claude-cli:haiku"


async def test_classifier_reads_a_valid_verdict() -> None:
    runner = _Runner({"asset": "ADBE", "direction": "SELL", "confidence": 0.65})
    result = await _client(runner).classify_news("t", "s", assets=("ADBE",))
    assert result is not None
    assert (result.asset, result.direction, result.confidence) == ("ADBE", "SELL", Decimal("0.65"))


async def test_failed_call_fails_closed() -> None:
    runner = _Runner(None, rc=1)
    assert await _client(runner).classify_relevance("t", "s", "x", assets=("ADBE",)) is None
