# [review:need-review] selfreview-05
# summary: integration tests for the narration step of report assembly — the
# text and its price are stored, and a failing provider still leaves a report.
"""Integration: `reports.services` with the narrator in the path.

The narration step has one property worth more than the text it produces: it
cannot cost the operator the report. The metrics are the expensive part —
nine SQL groups over a period — and an LLM that times out must not take them
with it.

What these lock down:
  * a narrative and what it cost land on the stored row
  * a provider that refuses leaves the metrics, marks the text unassembled,
    and keeps the report in the list
  * a narrator that breaks its own contract and raises does the same
  * the narrator is handed the stored metrics and nothing else — no prompt
    text, no transcript, no raw provider response
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.narrator import Narrative, Narrator
from src.reports.repo import get_report, list_reports
from src.reports.services import build_report

from tests.integration._reports_seed import (
    insert_classification,
    insert_news,
    insert_run,
    insert_synthesis,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=2)

NARRATIVE_TEXT = "Четыре прогона, одна сделка, отказ по вето."
NARRATIVE_COST = Decimal("0.024000")

# Keys that would mean a raw prompt, a transcript or a provider payload had
# leaked into the metrics — and from there into the narrator's prompt.
FORBIDDEN_KEYS = ("prompt_text", "raw_response", "content", "transcript")


class _Narrator:
    """Returns a fixed narrative and remembers what it was shown."""

    def __init__(self) -> None:
        self.seen: Mapping[str, Any] | None = None

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        self.seen = metrics
        return Narrative(text=NARRATIVE_TEXT, model="gpt-5.5", cost_usd=NARRATIVE_COST)


class _Refusing:
    """The contract-abiding failure: no narrative, no exception."""

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        return None


class _Exploding:
    """The contract-breaking failure: the report must survive it anyway."""

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        raise RuntimeError("provider is down")


async def _seed_one_tick(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="narrative", fetched_at=INSIDE)
        await insert_classification(conn, news_id=news_id, created_at=INSIDE, asset="US500")
        await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=INSIDE, decision="veto"
        )


async def _build(engine: AsyncEngine, narrator: Narrator) -> int:
    async with AsyncSession(engine) as session:
        report = await build_report(
            session,
            report_type="daily",
            period_start=PERIOD_START,
            period_end=PERIOD_END,
            narrator=narrator,
        )
        return report.id


def _keys(value: object) -> set[str]:
    """Every key anywhere in a nested metrics blob."""
    found: set[str] = set()
    if isinstance(value, Mapping):
        found |= set(value.keys())
        for item in value.values():
            found |= _keys(item)
    elif isinstance(value, list):
        for item in value:
            found |= _keys(item)
    return found


async def test_the_narrative_and_its_price_are_stored(reports_engine: AsyncEngine) -> None:
    await _seed_one_tick(reports_engine)

    report_id = await _build(reports_engine, _Narrator())

    async with AsyncSession(reports_engine) as session:
        stored = await get_report(session, report_id)

    assert stored is not None
    assert stored.narrative == NARRATIVE_TEXT
    assert stored.cost_usd == NARRATIVE_COST
    assert stored.metrics["has_data"] is True


async def test_a_refusing_provider_keeps_the_metrics(reports_engine: AsyncEngine) -> None:
    await _seed_one_tick(reports_engine)

    report_id = await _build(reports_engine, _Refusing())

    async with AsyncSession(reports_engine) as session:
        stored = await get_report(session, report_id)
        listed = await list_reports(session, limit=10, offset=0)

    assert stored is not None
    assert stored.narrative is None, "an unassembled text is NULL, not an apology"
    assert stored.cost_usd == Decimal("0")
    assert stored.metrics["funnel"][0]["count"] == 1
    assert [row.id for row in listed] == [report_id], "the report stays in the list"


async def test_a_narrator_that_raises_keeps_the_metrics(reports_engine: AsyncEngine) -> None:
    await _seed_one_tick(reports_engine)

    report_id = await _build(reports_engine, _Exploding())

    async with AsyncSession(reports_engine) as session:
        stored = await get_report(session, report_id)

    assert stored is not None
    assert stored.narrative is None
    assert stored.metrics["has_data"] is True


async def test_the_narrator_is_shown_the_metrics_and_nothing_raw(
    reports_engine: AsyncEngine,
) -> None:
    await _seed_one_tick(reports_engine)
    narrator = _Narrator()

    report_id = await _build(reports_engine, narrator)

    async with AsyncSession(reports_engine) as session:
        stored = await get_report(session, report_id)

    assert stored is not None
    assert narrator.seen == stored.metrics
    leaked = sorted(_keys(stored.metrics) & set(FORBIDDEN_KEYS))
    assert not leaked, f"raw provider text reached the metrics: {leaked}"
