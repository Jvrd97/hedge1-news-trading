# [review:need-review] integ-tests-llm
# summary: scripted `claude -p` runner + service factory for the analysis integration
#          tests — the LLM boundary is the CLI runner seam, never the real binary.
"""Fakes for the Claude CLI transport seam.

`FakeClaudeCLI` stands in for the subprocess runner the CLI adapters accept
(`runner=`). It reads the argv the adapter built — `--json-schema` says which
call it is, `--system-prompt` says which consilium seat is asking — and answers
with a CLI JSON envelope, so everything above the subprocess (envelope parsing,
the hallucination guard, vote parsing, the moderator, persistence) runs for real.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from src.analysis.adapters.claude_accounts import ClaudeAccount, ClaudeAccountPool
from src.analysis.adapters.claude_cli import ClaudeCLIClient
from src.analysis.adapters.claude_cli_filter import ClaudeCLIFilterClient
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig

SEAT_MODEL = "sonnet"
FILTER_MODEL = "haiku"
FILTER_MODEL_LABEL = f"claude-cli:{FILTER_MODEL}"

_CLI_FAILED_RC = 1
_ROLE_RE = re.compile(r"You are the (\w+)")
_DEFAULT_USAGE: dict[str, int] = {"input_tokens": 40, "output_tokens": 8}

Verdict = dict[str, Any]


def vote(
    direction: str,
    confidence: float,
    *,
    entry: float | None = None,
    tp: float | None = None,
    sl: float | None = None,
) -> Verdict:
    """Structured vote payload as the CLI returns it in `structured_output`."""
    payload: Verdict = {"direction": direction, "confidence": confidence, "rationale": "r"}
    for key, value in (
        ("entry_price_estimate", entry),
        ("take_profit_price", tp),
        ("stop_loss_price", sl),
    ):
        if value is not None:
            payload[key] = value
    return payload


def _flag(argv: list[str], name: str) -> str | None:
    return argv[argv.index(name) + 1] if name in argv else None


def _envelope(*, result: str = "", structured: Verdict | None = None) -> str:
    body: dict[str, object] = {
        "type": "result",
        "is_error": False,
        "result": result,
        "usage": _DEFAULT_USAGE,
        "total_cost_usd": 0.42,
    }
    if structured is not None:
        body["structured_output"] = structured
    return json.dumps(body)


@dataclass
class FakeClaudeCLI:
    """Scripted CLI. A `None` verdict for a call makes that call fail (rc=1)."""

    filter_verdict: Verdict | None = None
    classifier_verdict: Verdict | None = None
    # Seat role ("coordinator", "analyst", "optimist", "critic") -> final vote.
    votes: dict[str, Verdict | None] = field(default_factory=dict)
    chat_reply: str = "The tape and the news pack point the same way."
    early_stop: bool = True
    down: bool = False
    calls: list[list[str]] = field(default_factory=list)

    async def __call__(
        self, argv: list[str], stdin: str, env: Mapping[str, str]
    ) -> tuple[int, str, str]:
        self.calls.append(argv)
        if self.down:
            return _CLI_FAILED_RC, "", "claude: API Error: 500 Internal Server Error"
        schema = _flag(argv, "--json-schema")
        if schema is None:
            return 0, _envelope(result=self.chat_reply), ""
        properties = json.loads(schema).get("properties", {})
        answer: Verdict | None
        if "relevant" in properties:
            answer = self.filter_verdict
        elif "asset" in properties:
            answer = self.classifier_verdict
        elif "early_stop" in properties:
            answer = {"early_stop": self.early_stop}
        else:
            match = _ROLE_RE.search(_flag(argv, "--system-prompt") or "")
            answer = self.votes.get(match.group(1)) if match else None
        if answer is None:
            return _CLI_FAILED_RC, "", "claude: scripted failure"
        return 0, _envelope(structured=answer), ""

    def count(self, schema_key: str) -> int:
        """How many calls carried a JSON schema with this property."""
        return sum(
            1
            for argv in self.calls
            if (s := _flag(argv, "--json-schema")) is not None
            and schema_key in json.loads(s).get("properties", {})
        )


def fake_pool() -> ClaudeAccountPool:
    return ClaudeAccountPool([ClaudeAccount(name="claude-test")])


def make_service(
    engine: AsyncEngine,
    *,
    classifier_assets: tuple[str, ...] = ("US500", "GOLD", "OIL_CRUDE"),
    filter_threshold: float = 0.6,
    daily_budget_usd: Decimal = Decimal("10"),
    veto_threshold: float = 0.8,
) -> AnalysisServiceImpl:
    seat = SeatConfig(SEAT_MODEL)
    return AnalysisServiceImpl(
        sessionmaker=async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False),
        filter_threshold=filter_threshold,
        daily_budget_usd=daily_budget_usd,
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(coordinator=seat, analyst=seat, critic=seat, optimist=seat),
        veto_threshold=veto_threshold,
        classifier_assets=classifier_assets,
        filter_model=FILTER_MODEL,
    )


def wire_cli(
    svc: AnalysisServiceImpl, fake: FakeClaudeCLI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Route the filter and every consilium seat of `svc` through `fake`."""
    pool = fake_pool()
    svc._filter = ClaudeCLIFilterClient(model=FILTER_MODEL, runner=fake, pool=pool)

    def seat(config: SeatConfig) -> ClaudeCLIClient:
        return ClaudeCLIClient(model=config.model, effort=config.effort, runner=fake, pool=pool)

    monkeypatch.setattr(svc, "_seat", seat)
