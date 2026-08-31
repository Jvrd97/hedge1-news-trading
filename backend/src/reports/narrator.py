# [review:need-review] selfreview-05
# summary: the LLM pass over a report — renders the computed metrics as bounded
# tables, asks one model to read them, and returns text plus what it cost.
"""Turning a report's numbers into a paragraph an operator will read.

Everything in this module exists because of one constraint. A day is four
ticks: about 1200 rows in `llm_calls`, 300 consilium replies, 800 articles
with their bodies. Feeding any of that raw into a prompt is hundreds of
thousands of tokens and fits in no context window, so the narrator never sees
it. What it sees is `system_reports.metrics` — counters, shares, money,
latencies, and the capped case lists each metric group already carries.

That gives the module its three rules.

**Only the metrics.** `narrate` takes a mapping and nothing else — no session,
no connection, no way to reach a transcript even if a future prompt wanted
one. The boundary is the signature.

**Bounded, not proportional.** Every list is cut to `MAX_TABLE_ROWS`, every
string to `MAX_TEXT_CHARS`, and the whole rendering to `MAX_PROMPT_CHARS`. A
period holding a hundred times more runs produces about the same prompt; the
counters gain digits and that is all. The caps are the narrator's own, not
borrowed from the metric groups — a group that grows a list tomorrow must not
be able to grow the prompt.

**The numbers are the model's, not its own.** The system prompt says every
figure must appear in the tables. That is an instruction, not an enforcement,
which is exactly why the tables carry every number the text could need: the
model is never in a position where inventing one is the only way to answer.

A provider that fails produces no narrative rather than a hedged one. The
report keeps its metrics and says the text was not assembled — half a
narrative built on a failed call would be worse than none.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

logger = logging.getLogger(__name__)

# Rows of any one table that reach the prompt. Twenty is enough to see a shape
# — the slowest calls, the costliest runs, the failures that repeat — and the
# counters above the table carry the totals the sample cannot.
MAX_TABLE_ROWS = 20

# Any single string value: an error message, a headline, a rationale. Long
# enough to recognise what went wrong, short enough that fifty of them do not
# become the prompt.
MAX_TEXT_CHARS = 200

# Hard ceiling on the rendered metrics. Reached only if a future group adds
# many tables at once; the caps above keep normal periods far below it.
MAX_PROMPT_CHARS = 20_000

# Appended wherever something was cut, so the model reads a sample as a sample.
TRUNCATION_MARK = "…"
OMITTED_ROWS_TEMPLATE = "({count} more rows not shown)"
EMPTY_TABLE = "(none)"

# JSONB has no NULL of its own in the rendered text; "null" is unambiguous
# where an em dash would read as a value.
NULL_TEXT = "null"

# The operator reads this; the code around it stays English.
NARRATIVE_LANGUAGE = "Russian"

NO_INVENTED_NUMBERS_RULE = (
    "Every number you state must appear in the tables below. Do not compute, "
    "estimate, or recall any other figure. When something the tables cannot "
    "answer matters, say that it is not measured."
)

SYSTEM_PROMPT = (
    "You review an automated news-to-trade pipeline for the engineer who "
    "runs it.\n"
    "You are given the metrics one reporting period produced: counters, "
    "shares, money, latencies, and a capped sample of the individual cases "
    "behind them. Raw transcripts and full prompts are deliberately absent — "
    "the numbers are the evidence.\n"
    f"{NO_INVENTED_NUMBERS_RULE}\n"
    "Write at most six short paragraphs: what the period did, where the "
    "pipeline lost the most work, what it cost, what broke, how the trades "
    "turned out, and the one change worth making next. Name the metric behind "
    "every claim. Say plainly when a period was quiet — an empty window is an "
    "answer, not a failure.\n"
    f"Answer in {NARRATIVE_LANGUAGE}. Plain Markdown, no heading above level 3."
)


@dataclass(frozen=True, slots=True)
class Narrative:
    """One assembled narrative: the text, who wrote it, what it cost."""

    text: str
    model: str
    cost_usd: Decimal


class CompletionReply(Protocol):
    """What an LLM adapter returns. Read-only, so a frozen record satisfies it."""

    @property
    def content(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def cost_usd(self) -> Decimal: ...


class Completion(Protocol):
    """One free-form call to a named model. `None` means the provider refused."""

    async def __call__(
        self, messages: list[dict[str, str]], *, model: str
    ) -> CompletionReply | None: ...


class Narrator(Protocol):
    """Metrics in, text out. `None` is "no narrative", never a partial one."""

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None: ...


def render_metrics(metrics: Mapping[str, Any]) -> str:
    """The metrics as bounded sections of numbers.

    Structure-driven rather than group-driven: scalars become `key: value`
    lines, lists of records become tables, nested mappings become subsections.
    A metric group added later renders without touching this function, and —
    more to the point — cannot enlarge the prompt beyond the caps.
    """
    lines: list[str] = []
    scalars = [(key, value) for key, value in metrics.items() if not _is_nested(value)]
    if scalars:
        lines.append(_heading("period", 1))
        lines.extend(f"{key}: {_scalar(value)}" for key, value in scalars)
    for key, value in metrics.items():
        if _is_nested(value):
            lines.extend(_section(key, value, 1))
    return _clip("\n".join(lines), MAX_PROMPT_CHARS)


def build_prompt(metrics: Mapping[str, Any]) -> list[dict[str, str]]:
    """The verbatim messages submitted for one report."""
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": render_metrics(metrics)},
    ]


class LLMNarrator:
    """The narrator the pipeline actually uses: one model, one call, no state.

    Fail-closed by contract. Any provider failure — a refusal, a timeout, an
    unconfigured key — comes back as `None`, because a report whose metrics
    are stored and whose text is missing is a usable report, and a report that
    raised on the way to being written is not one at all.
    """

    def __init__(self, complete: Completion, *, model: str) -> None:
        self._complete = complete
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        try:
            reply = await self._complete(build_prompt(metrics), model=self._model)
        except Exception:
            # Deliberately broad: an adapter, an HTTP stack and a missing
            # credential all fail differently, and none of them is worth
            # losing the report over. Logged with the model, never with the
            # prompt — the metrics are the operator's, not the log's.
            logger.warning("report_narrative_call_failed model=%s", self._model, exc_info=True)
            return None
        if reply is None:
            logger.warning("report_narrative_refused model=%s", self._model)
            return None
        text = reply.content.strip()
        if not text:
            logger.warning("report_narrative_empty model=%s", reply.model)
            return None
        return Narrative(text=text, model=reply.model, cost_usd=reply.cost_usd)


def _is_nested(value: object) -> bool:
    return isinstance(value, (Mapping, list))


def _heading(name: str, level: int) -> str:
    return f"{'#' * level} {name}"


def _section(name: str, value: object, level: int) -> list[str]:
    """One named block: a table for a list, a subsection tree for a mapping."""
    if isinstance(value, Mapping):
        lines = [_heading(name, level)]
        lines.extend(
            f"{key}: {_scalar(item)}"
            for key, item in value.items()
            if not _is_nested(item)
        )
        for key, item in value.items():
            if _is_nested(item):
                lines.extend(_section(key, item, level + 1))
        return lines
    return [_heading(name, level), *_table(value)]


def _table(rows: object) -> list[str]:
    """A list as rows. Records share a header; anything else is one per line."""
    if not isinstance(rows, Sequence) or isinstance(rows, str):
        return [_scalar(rows)]
    if not rows:
        return [EMPTY_TABLE]
    shown = rows[:MAX_TABLE_ROWS]
    lines: list[str] = []
    first = shown[0]
    if isinstance(first, Mapping):
        columns = list(first.keys())
        lines.append(" | ".join(columns))
        lines.extend(
            " | ".join(_scalar(row.get(column)) for column in columns)
            if isinstance(row, Mapping)
            else _scalar(row)
            for row in shown
        )
    else:
        lines.extend(_scalar(row) for row in shown)
    if len(rows) > MAX_TABLE_ROWS:
        lines.append(OMITTED_ROWS_TEMPLATE.format(count=len(rows) - MAX_TABLE_ROWS))
    return lines


def _scalar(value: object) -> str:
    """One cell. Anything still structured collapses to clipped compact JSON."""
    if value is None:
        return NULL_TEXT
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return _clip(value, MAX_TEXT_CHARS)
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    return _clip(json.dumps(value, ensure_ascii=False, default=str), MAX_TEXT_CHARS)


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - len(TRUNCATION_MARK)] + TRUNCATION_MARK
