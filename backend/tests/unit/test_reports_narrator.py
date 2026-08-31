# [review:need-review] selfreview-05
# summary: unit tests for reports.narrator — the prompt is built from metrics
# only, it is bounded rather than linear in the size of the period, and a
# provider that refuses produces no narrative.
"""Unit: the report narrator.

The narrator is the one place where a report meets an LLM, and the whole
reason it exists as its own module is a size constraint: four ticks a day put
~1200 rows in `llm_calls`, ~300 consilium replies and ~800 article bodies into
the tables a report reads. None of that text may reach the prompt. What
reaches it is the computed metrics — tables of numbers plus a capped sample of
the cases behind them.

So these tests check three things and not much else:
  * the prompt carries the numbers, and the instruction not to invent others
  * the prompt is bounded — a hundredfold period is not a hundredfold prompt
  * a provider that fails or answers with nothing yields no narrative at all,
    rather than a narrative saying nothing
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from src.reports.narrator import (
    MAX_PROMPT_CHARS,
    MAX_TABLE_ROWS,
    MAX_TEXT_CHARS,
    NO_INVENTED_NUMBERS_RULE,
    OMITTED_ROWS_TEMPLATE,
    LLMNarrator,
    build_prompt,
    render_metrics,
)

# A day is four ticks. The tables are sized off that, so "runs" is the unit a
# period grows in.
RUNS_IN_A_DAY = 4
CALLS_PER_RUN = 300

# Two period sizes to compare. The small one is already past the row cap, so
# what the comparison measures is growth of a capped prompt, not the step from
# uncapped to capped.
SMALL_PERIOD_RUNS = MAX_TABLE_ROWS * 2
HUGE_PERIOD_RUNS = SMALL_PERIOD_RUNS * 100

# The prompt may grow a little between the two — counters gain digits — but
# nothing like the hundredfold growth of the input.
GROWTH_TOLERANCE = 1.5
# What the same two periods do to the raw metrics blob, for contrast.
MIN_RAW_GROWTH = 50


class _Reply:
    """What an adapter hands back: text, the model that wrote it, the price."""

    def __init__(self, content: str, *, model: str = "gpt-5.5", cost: str = "0.02") -> None:
        self.content = content
        self.model = model
        self.cost_usd = Decimal(cost)


class _Recorder:
    """A completion stub that remembers what it was asked."""

    def __init__(self, reply: _Reply | None) -> None:
        self.reply = reply
        self.messages: list[dict[str, str]] | None = None
        self.model: str | None = None

    async def __call__(
        self, messages: list[dict[str, str]], *, model: str
    ) -> _Reply | None:
        self.messages = messages
        self.model = model
        return self.reply


class _Exploding:
    """A provider that fails the way a network does — by raising."""

    async def __call__(
        self, messages: list[dict[str, str]], *, model: str
    ) -> _Reply | None:
        raise RuntimeError("upstream is down")


def _metrics_for_runs(runs: int) -> dict[str, Any]:
    """A metrics blob shaped like the collector's, sized by a run count.

    Deliberately uncapped: the metric groups cap their own lists, and the
    point of these tests is that the narrator does not lean on that.
    """
    return {
        "period_start": "2026-08-30T00:00:00+00:00",
        "period_end": "2026-08-31T00:00:00+00:00",
        "has_data": True,
        "funnel": [
            {"stage": "news", "count": runs * CALLS_PER_RUN, "kept_pct": None},
            {"stage": "signals", "count": runs, "kept_pct": 1.5},
        ],
        "cost": {
            "total_usd": "12.500000",
            "calls": runs * CALLS_PER_RUN,
            "by_run": [
                {"run_id": index, "calls": CALLS_PER_RUN, "cost_usd": "0.041666"}
                for index in range(runs)
            ],
        },
        "reliability": {
            "runs": runs,
            "failed_runs": [
                {"run_id": index, "error": "broker refused: " + "x" * 4000}
                for index in range(runs)
            ],
        },
    }


def _prompt_chars(metrics: dict[str, Any]) -> int:
    return sum(len(message["content"]) for message in build_prompt(metrics))


def test_the_prompt_carries_the_numbers_it_was_given() -> None:
    rendered = render_metrics(_metrics_for_runs(RUNS_IN_A_DAY))

    assert "funnel" in rendered
    assert str(RUNS_IN_A_DAY * CALLS_PER_RUN) in rendered
    assert "12.500000" in rendered


def test_the_prompt_forbids_numbers_that_are_not_in_the_tables() -> None:
    system = build_prompt(_metrics_for_runs(RUNS_IN_A_DAY))[0]

    assert system["role"] == "system"
    assert NO_INVENTED_NUMBERS_RULE in system["content"]


def test_a_long_case_text_is_cut_to_the_named_limit() -> None:
    error = "y" * (MAX_TEXT_CHARS * 10)
    rendered = render_metrics({"reliability": {"failed_runs": [{"error": error}]}})

    assert error not in rendered
    assert "y" * MAX_TEXT_CHARS not in rendered
    assert "y" * (MAX_TEXT_CHARS // 2) in rendered


def test_a_long_table_is_cut_and_says_so() -> None:
    total_rows = MAX_TABLE_ROWS * 3
    rows = [{"run_id": index} for index in range(total_rows)]
    rendered = render_metrics({"cost": {"by_run": rows}})

    assert OMITTED_ROWS_TEMPLATE.format(count=total_rows - MAX_TABLE_ROWS) in rendered
    assert str(total_rows - 1) not in rendered


def test_a_hundredfold_period_is_not_a_hundredfold_prompt() -> None:
    small = _metrics_for_runs(SMALL_PERIOD_RUNS)
    huge = _metrics_for_runs(HUGE_PERIOD_RUNS)

    raw_growth = len(json.dumps(huge)) / len(json.dumps(small))
    assert raw_growth > MIN_RAW_GROWTH, "the input must actually have grown"

    assert _prompt_chars(huge) <= _prompt_chars(small) * GROWTH_TOLERANCE


def test_the_prompt_stays_under_its_ceiling_whatever_the_period_holds() -> None:
    for runs in (RUNS_IN_A_DAY, SMALL_PERIOD_RUNS, HUGE_PERIOD_RUNS):
        assert len(render_metrics(_metrics_for_runs(runs))) <= MAX_PROMPT_CHARS


async def test_the_narrative_carries_the_text_the_model_and_the_price() -> None:
    complete = _Recorder(_Reply("Четыре прогона, ни одной сделки.", cost="0.031"))

    narrative = await LLMNarrator(complete, model="gpt-5.5").narrate(
        _metrics_for_runs(RUNS_IN_A_DAY)
    )

    assert narrative is not None
    assert narrative.text == "Четыре прогона, ни одной сделки."
    assert narrative.model == "gpt-5.5"
    assert narrative.cost_usd == Decimal("0.031")


async def test_the_configured_model_is_the_one_asked() -> None:
    complete = _Recorder(_Reply("text"))

    await LLMNarrator(complete, model="gpt-4o-mini").narrate(_metrics_for_runs(1))

    assert complete.model == "gpt-4o-mini"


async def test_a_refusing_provider_yields_no_narrative() -> None:
    narrator = LLMNarrator(_Recorder(None), model="gpt-5.5")

    assert await narrator.narrate(_metrics_for_runs(RUNS_IN_A_DAY)) is None


async def test_a_provider_that_raises_yields_no_narrative() -> None:
    narrator = LLMNarrator(_Exploding(), model="gpt-5.5")

    assert await narrator.narrate(_metrics_for_runs(RUNS_IN_A_DAY)) is None


async def test_an_empty_answer_is_not_a_narrative() -> None:
    narrator = LLMNarrator(_Recorder(_Reply("   \n  ")), model="gpt-5.5")

    assert await narrator.narrate(_metrics_for_runs(RUNS_IN_A_DAY)) is None
