# [review:need-review] news-themes
# summary: relevance filter + stage-1 classifier backed by `codex exec`; both
# calls accept the tick's thematic shocks like the OpenAI adapter does.
"""Codex CLI adapter for the filter and classifier stages.

Same contract as the two methods of `OpenAIClient` it replaces —
`classify_relevance` and `classify_news` — but the model is reached by
spawning `codex exec` rather than posting to api.openai.com. Prompts, JSON
schemas and the hallucination guard are the OpenAI adapter's own, so only the
transport differs.

Measured on codex-cli 0.157.1 with a ChatGPT login: one call is ~19.5k prompt
tokens (the default agent context cannot be switched off) and ~8s at
`model_reasoning_effort=low`. Calls are one-shot and `--ephemeral`: there is
no session to reuse, each article is independent.

Cost is reported as zero. The call is billed against the subscription, not
per token, and recording a list-price estimate would trip the daily budget
that guards the genuinely metered stages (same reasoning as `claude_cli`).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.analysis.adapters.openai import (
    _CLASSIFIER_USER_TEMPLATE,
    _FILTER_JSON_SCHEMA,
    _FILTER_TEXT_LIMIT,
    _FILTER_USER_TEMPLATE,
    OpenAIFilterResult,
    _build_classifier_json_schema,
    _build_classifier_system_prompt,
    _build_filter_system_prompt,
    _opt_float,
    _prompt_messages,
)
from src.analysis.concurrency import openai_semaphore
from src.analysis.schemas import Classification
from src.analysis.themes import ThemePrompt

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from src.analysis.cost_tracker import CostTracker
    from src.analysis.instruments import InstrumentLabels

logger = logging.getLogger(__name__)

MODEL_LABEL = "codex-cli"

# Isolation flags: no persisted session, no user config / rules (auth still
# comes from CODEX_HOME), no write access, no git-repo requirement.
_BASE_FLAGS: tuple[str, ...] = (
    "exec",
    "--ephemeral",
    "--skip-git-repo-check",
    "--ignore-user-config",
    "--ignore-rules",
    "-s",
    "read-only",
    "--json",
)

# A wedged process must not stall a tick; observed latency is ~8s.
_CALL_TIMEOUT_SECONDS = 120.0
_STDERR_LOG_LIMIT = 500


async def _spawn(argv: list[str], stdin: str) -> tuple[int, str, str]:
    """Run the CLI with the prompt on stdin. Returns (rc, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(
            proc.communicate(stdin.encode()), timeout=_CALL_TIMEOUT_SECONDS
        )
    except TimeoutError:
        proc.kill()
        await proc.wait()
        return 1, "", f"codex cli timed out after {_CALL_TIMEOUT_SECONDS}s"
    return proc.returncode or 0, out.decode(), err.decode()


def _parse_events(stdout: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return (verdict, usage) from the JSONL stream, None if the turn failed.

    The verdict is the last `agent_message` text; with `--output-schema` it is
    a JSON object. Non-JSON lines are skipped rather than fatal."""
    verdict_text: str | None = None
    usage: dict[str, Any] = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "turn.failed":
            return None
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
        item = event.get("item")
        if (
            kind == "item.completed"
            and isinstance(item, dict)
            and item.get("type") == "agent_message"
            and isinstance(item.get("text"), str)
        ):
            verdict_text = item["text"]
    if verdict_text is None:
        return None
    try:
        verdict = json.loads(verdict_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(verdict, dict):
        return None
    return verdict, usage


def _int(raw: object) -> int:
    return int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0


class CodexCLIClient:
    """Filter + classifier on `codex exec`. Stateless; safe to share."""

    def __init__(
        self,
        *,
        binary: str = "codex",
        effort: str = "low",
        runner: Callable[[list[str], str], Awaitable[tuple[int, str, str]]] | None = None,
    ) -> None:
        self._binary = binary
        self._effort = effort
        self._run = runner if runner is not None else _spawn

    async def _call(
        self, messages: list[dict[str, str]], schema: dict[str, object]
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        fd, name = tempfile.mkstemp(prefix="codex-schema-", suffix=".json")
        try:
            with os.fdopen(fd, "w") as fh:
                json.dump(schema, fh)
            argv = [
                self._binary,
                *_BASE_FLAGS,
                "--output-schema",
                name,
                "-c",
                f"model_reasoning_effort={self._effort}",
                "-",
            ]
            prompt = "\n\n".join(m["content"] for m in messages)
            async with openai_semaphore():
                rc, out, err = await self._run(argv, prompt)
        finally:
            with contextlib.suppress(OSError):
                os.unlink(name)
        if rc != 0:
            logger.warning("codex cli failed rc=%d — fail-closed: %s", rc, err[:_STDERR_LOG_LIMIT])
            return None
        parsed = _parse_events(out)
        if parsed is None:
            logger.warning("codex cli returned no usable verdict — fail-closed")
        return parsed

    async def classify_relevance(
        self,
        title: str,
        snippet: str,
        text: str,
        *,
        assets: tuple[str, ...],
        labels: InstrumentLabels | None = None,
        cost_tracker: CostTracker | None = None,
        themes: tuple[ThemePrompt, ...] = (),
    ) -> OpenAIFilterResult | None:
        """Relevance filter. None on any failure (fail-closed)."""
        messages = _prompt_messages(
            _build_filter_system_prompt(assets, labels, themes=themes),
            _FILTER_USER_TEMPLATE.format(
                title=title,
                snippet=snippet or "(no snippet)",
                text=text[:_FILTER_TEXT_LIMIT] or "(no text)",
            ),
        )
        schema = _FILTER_JSON_SCHEMA["schema"]
        assert isinstance(schema, dict)
        parsed = await self._call(messages, schema)
        if parsed is None:
            return None
        verdict, usage = parsed
        relevant = verdict.get("relevant")
        if not isinstance(relevant, bool):
            logger.warning("codex filter verdict has no boolean `relevant`")
            return None
        return OpenAIFilterResult(
            relevant=relevant,
            confidence=_opt_float(verdict.get("confidence")),
            impact=_opt_float(verdict.get("impact")),
            prompt_tokens=_int(usage.get("input_tokens")),
            completion_tokens=_int(usage.get("output_tokens")),
            cost_usd=Decimal("0"),
            prompt_text=messages,
        )

    async def classify_news(
        self,
        title: str,
        snippet: str,
        *,
        assets: tuple[str, ...],
        labels: InstrumentLabels | None = None,
        cost_tracker: CostTracker | None = None,
        themes: tuple[ThemePrompt, ...] = (),
    ) -> Classification | None:
        """Stage-1 classification. None on any failure (fail-closed)."""
        if not assets:
            logger.warning("classify_news called with empty assets tuple — skipping")
            return None
        messages = _prompt_messages(
            _build_classifier_system_prompt(assets, labels, themes=themes),
            _CLASSIFIER_USER_TEMPLATE.format(title=title, snippet=snippet or "(no snippet)"),
        )
        schema = _build_classifier_json_schema(assets)["schema"]
        assert isinstance(schema, dict)
        started = time.perf_counter()
        parsed = await self._call(messages, schema)
        if parsed is None:
            return None
        verdict, _usage = parsed
        latency_ms = int((time.perf_counter() - started) * 1000)

        raw_asset = verdict.get("asset")
        raw_direction = verdict.get("direction")
        raw_confidence = verdict.get("confidence")
        asset: str | None = None
        direction: str | None = None
        confidence: Decimal | None = None
        if raw_asset != "NONE" and raw_asset in assets:
            candidate_conf = (
                Decimal(str(raw_confidence))
                if isinstance(raw_confidence, (int, float)) and not isinstance(raw_confidence, bool)
                else None
            )
            if raw_direction in ("BUY", "SELL") and candidate_conf is not None:
                asset, direction, confidence = raw_asset, raw_direction, candidate_conf
        return Classification(
            asset=asset,
            direction=direction,
            confidence=confidence,
            model=MODEL_LABEL,
            raw_response=verdict,
            latency_ms=latency_ms,
            cost_usd=Decimal("0"),
            prompt_text=messages,
        )
