# [review:need-review] claude-accounts news-themes
# summary: relevance filter + stage-1 classifier + keyword suggestion on `claude -p`
#          (claude.ai subscription, account ladder) — replaces the OpenAI API and Codex CLI.
"""Claude CLI adapter for the high-volume stages: filter and classifier.

Same contract as the `OpenAIClient` methods it replaces — `classify_relevance`
and `classify_news` — with the prompts, JSON schemas and hallucination guard
taken from the OpenAI module, so only the transport differs. Each call is a
one-shot `claude -p` without session persistence: articles are independent.

Cost is reported as zero: the call is billed against the subscription, and a
list-price estimate would trip the daily budget meant for metered spend.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from src.analysis.adapters.claude_cli import ClaudeCLIClient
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

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from src.analysis.adapters.claude_accounts import ClaudeAccountPool
    from src.analysis.cost_tracker import CostTracker
    from src.analysis.instruments import InstrumentLabels
    from src.analysis.themes import ThemePrompt

logger = logging.getLogger(__name__)

MODEL_LABEL_PREFIX = "claude-cli:"

_KEYWORDS_SYSTEM_PROMPT = (
    "You generate search keywords for the Currents News API. Given a"
    " Capital.com epic (a tradeable instrument code, optionally"
    " followed by the instrument name and asset class in"
    " parentheses — trust the name over the code), return a short"
    " comma-separated list of 3-6 English keywords/phrases that"
    " maximize recall of news articles likely to move that instrument"
    " over the next 1-24 hours. Prefer the instrument's common name,"
    " its ticker, the underlying asset, and 1-2 macro drivers."
    " No prose, no quotes, no explanations."
)
_KEYWORDS_SCHEMA: dict[str, object] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {"keywords": {"type": "string"}},
    "required": ["keywords"],
}


def _int(raw: object) -> int:
    return int(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0


class ClaudeCLIFilterClient:
    """Filter + classifier on `claude -p`. Stateless; safe to share."""

    def __init__(
        self,
        *,
        model: str,
        binary: str = "claude",
        runner: Callable[[list[str], str, Mapping[str, str]], Awaitable[tuple[int, str, str]]]
        | None = None,
        pool: ClaudeAccountPool | None = None,
    ) -> None:
        self._model = model
        self._binary = binary
        self._runner = runner
        self._pool = pool

    @property
    def model_label(self) -> str:
        return f"{MODEL_LABEL_PREFIX}{self._model}"

    async def _call(
        self, messages: list[dict[str, str]], schema: object
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        client = ClaudeCLIClient(
            model=self._model,
            binary=self._binary,
            runner=self._runner,
            pool=self._pool,
            persist_sessions=False,
        )
        async with openai_semaphore():
            return await client.structured(messages, schema)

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
        parsed = await self._call(messages, _FILTER_JSON_SCHEMA["schema"])
        if parsed is None:
            return None
        verdict, usage = parsed
        relevant = verdict.get("relevant")
        if not isinstance(relevant, bool):
            logger.warning("claude filter verdict has no boolean `relevant`")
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
        started = time.perf_counter()
        parsed = await self._call(messages, _build_classifier_json_schema(assets)["schema"])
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
        # Hallucination guard: an asset outside the live tradeable set is NONE.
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
            model=self.model_label,
            raw_response=verdict,
            latency_ms=latency_ms,
            cost_usd=Decimal("0"),
            prompt_text=messages,
        )

    async def suggest_keywords_for_epic(self, epic: str, *, label: str | None = None) -> str:
        """Comma-separated Currents keywords for an epic. Raises on failure:
        this is an interactive admin call, the UI shows the error."""
        messages = _prompt_messages(_KEYWORDS_SYSTEM_PROMPT, f"Epic: {label or epic}")
        parsed = await self._call(messages, _KEYWORDS_SCHEMA)
        if parsed is None:
            raise RuntimeError("Claude CLI returned no keywords (see server log)")
        return str(parsed[0].get("keywords", "")).strip()
