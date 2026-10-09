# [review:need-review] selfreview-05
# summary: integration — the reports endpoints: list, detail, 404, manual
# collection over an arbitrary window, and the narrative on a collected report.
"""Integration: the `/api/reports` endpoints.

Boundary: testcontainers Postgres behind an ASGITransport FastAPI client —
the same shape the rest of the endpoint suite uses.

What these lock down:
  * an empty database lists nothing rather than failing
  * a manual collection returns the stored report, metrics included
  * the detail endpoint reads back what collection wrote
  * an unknown id is 404, a backwards period is 422
  * collecting over a quiet window succeeds and says there was no data
  * a collected report carries its narrative and what the narration cost

The narrator is stubbed for the whole file: no endpoint test may reach a
provider, and the seam is `services.configured_narrator`, the one place that
turns the stored model name into a client.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from src.reports.narrator import Narrative, Narrator
from src.shared.config import get_settings
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

from tests.integration._reports_seed import (
    insert_classification,
    insert_news,
    insert_run,
    insert_synthesis,
)

pytestmark = pytest.mark.usefixtures("clean_reports_db")

PERIOD_START = datetime(2026, 8, 20, tzinfo=UTC)
PERIOD_END = datetime(2026, 8, 21, tzinfo=UTC)
INSIDE = PERIOD_START + timedelta(hours=4)

NARRATIVE_TEXT = "Одна новость, один синтез, ни одного сигнала."
NARRATIVE_COST = Decimal("0.018000")


class _FixedNarrative:
    """Stands in for the LLM pass so the endpoint suite stays offline."""

    async def narrate(self, metrics: Mapping[str, Any]) -> Narrative | None:
        return Narrative(text=NARRATIVE_TEXT, model="stub", cost_usd=NARRATIVE_COST)


@pytest.fixture(autouse=True)
def _stub_narrator() -> Iterator[None]:
    async def _configured(session: AsyncSession) -> Narrator:
        return _FixedNarrative()

    with patch("src.reports.services.configured_narrator", _configured):
        yield


def _client() -> AsyncClient:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    app = create_app()
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"X-Requested-With": "hedge1"},
    )


def _collect_body(
    start: datetime = PERIOD_START,
    end: datetime = PERIOD_END,
    report_type: str = "daily",
) -> dict[str, str]:
    return {
        "report_type": report_type,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
    }


async def _seed_one_tick(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        run_id = await insert_run(conn, started_at=INSIDE)
        news_id = await insert_news(conn, key="api", fetched_at=INSIDE)
        await insert_classification(conn, news_id=news_id, created_at=INSIDE, asset="US500")
        await insert_synthesis(
            conn, tick_id=run_id, asset="US500", created_at=INSIDE, decision="scatter"
        )


async def test_list_is_empty_before_anything_is_collected(
    reports_engine: AsyncEngine,
) -> None:
    async with _client() as client:
        response = await client.get("/api/reports")

    assert response.status_code == 200
    assert response.json() == []


async def test_manual_collection_returns_the_stored_report(
    reports_engine: AsyncEngine,
) -> None:
    await _seed_one_tick(reports_engine)

    async with _client() as client:
        response = await client.post("/api/reports/collect", json=_collect_body())

    assert response.status_code == 201
    body = response.json()
    assert body["report_type"] == "daily"
    assert body["narrative"] == NARRATIVE_TEXT
    assert Decimal(body["cost_usd"]) == NARRATIVE_COST
    assert body["metrics"]["has_data"] is True
    funnel = {stage["stage"]: stage["count"] for stage in body["metrics"]["funnel"]}
    assert funnel["news"] == 1
    assert funnel["relevant"] == 1
    reasons = {row["reason"]: row["count"] for row in body["metrics"]["refusals"]["by_reason"]}
    assert reasons["scatter"] == 1


async def test_detail_reads_back_what_collection_wrote(
    reports_engine: AsyncEngine,
) -> None:
    await _seed_one_tick(reports_engine)

    async with _client() as client:
        created = await client.post("/api/reports/collect", json=_collect_body())
        report_id = created.json()["id"]
        detail = await client.get(f"/api/reports/{report_id}")
        listed = await client.get("/api/reports")

    assert detail.status_code == 200
    assert detail.json() == created.json()
    assert [row["id"] for row in listed.json()] == [report_id]


async def test_unknown_report_is_404(reports_engine: AsyncEngine) -> None:
    async with _client() as client:
        response = await client.get("/api/reports/999999")

    assert response.status_code == 404


async def test_backwards_period_is_422(reports_engine: AsyncEngine) -> None:
    async with _client() as client:
        response = await client.post(
            "/api/reports/collect", json=_collect_body(PERIOD_END, PERIOD_START)
        )

    assert response.status_code == 422


async def test_unknown_report_type_is_422(reports_engine: AsyncEngine) -> None:
    async with _client() as client:
        response = await client.post(
            "/api/reports/collect", json=_collect_body(report_type="hourly")
        )

    assert response.status_code == 422


async def test_collecting_a_quiet_window_succeeds(reports_engine: AsyncEngine) -> None:
    """The three UI presets include windows where nothing ran; that is not an error."""
    async with _client() as client:
        response = await client.post(
            "/api/reports/collect",
            json=_collect_body(PERIOD_END, PERIOD_END + timedelta(days=7), "weekly"),
        )

    assert response.status_code == 201
    body = response.json()
    assert body["report_type"] == "weekly"
    assert body["metrics"]["has_data"] is False
    assert all(stage["count"] == 0 for stage in body["metrics"]["funnel"])


async def test_a_collected_report_is_listed_as_having_a_narrative(
    reports_engine: AsyncEngine,
) -> None:
    """`has_narrative` is what the list uses to say the text was assembled."""
    await _seed_one_tick(reports_engine)

    async with _client() as client:
        await client.post("/api/reports/collect", json=_collect_body())
        listed = await client.get("/api/reports")

    assert [row["has_narrative"] for row in listed.json()] == [True]
