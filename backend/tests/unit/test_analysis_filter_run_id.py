# [review:need-review] news-themes
# summary: the fake filter client accepts the new `themes` kwarg
"""`_run_filter` stamps `tick_id` onto `llm_calls.run_id`.

Per Slice 0 of the dashboard runs feature, the orchestrator threads the
`orchestrator_runs.id` (a.k.a. `tick_id`) into every filter LLM call so the
runs-detail dashboard can aggregate cost per run. This test pins that wiring
without standing up Postgres: a fake AsyncSession captures every `add()` call
and we inspect the captured `LLMCall` row.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from src.analysis.adapters.openai import OpenAIFilterResult
from src.analysis.models import LLMCall
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig

pytestmark = pytest.mark.asyncio


class _FakeOpenAI:
    async def classify_relevance(
        self,
        title: str,
        snippet: str,
        text: str,
        *,
        assets: tuple[str, ...],
        labels: object | None = None,
        cost_tracker: object | None = None,
        themes: tuple[object, ...] = (),
    ) -> OpenAIFilterResult:
        return OpenAIFilterResult(
            relevant=True,
            confidence=0.9,
            prompt_tokens=10,
            completion_tokens=1,
            cost_usd=Decimal("0.0001"),
        )


def _make_session_capturing_adds() -> tuple[MagicMock, list[Any]]:
    added: list[Any] = []
    session = MagicMock()
    session.add = MagicMock(side_effect=added.append)
    session.commit = AsyncMock()
    return session, added


def _make_svc() -> AnalysisServiceImpl:
    seat = SeatConfig(model="m", effort="low")
    svc = AnalysisServiceImpl(
        sessionmaker=MagicMock(),  # unused — _run_filter takes a session arg
        http=httpx.AsyncClient(),
        filter_threshold=0.5,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key=None,
        openrouter_api_key="k",
        consilium_provider="openrouter",
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(
            coordinator=seat, analyst=seat, critic=seat, optimist=seat
        ),
        veto_threshold=0.5,
        classifier_assets=("US500",),
    )
    svc._openai = _FakeOpenAI()  # type: ignore[assignment]
    return svc


async def test_run_filter_stamps_tick_id_on_llm_calls_row() -> None:
    svc = _make_svc()
    session, added = _make_session_capturing_adds()

    outcome, passed = await svc._run_filter(
        session,
        news_id=42,
        title="Fed raises rates",
        snippet="macro",
        text="full text",
        tick_id=777,
    )

    assert passed is True
    assert outcome.decision == "relevant"
    llm_rows = [row for row in added if isinstance(row, LLMCall)]
    assert len(llm_rows) == 1
    assert llm_rows[0].run_id == 777
    assert llm_rows[0].news_id == 42


async def test_run_filter_run_id_null_when_tick_id_omitted() -> None:
    """Direct callers (tests, ad-hoc CLI) may omit tick_id — row keeps NULL."""
    svc = _make_svc()
    session, added = _make_session_capturing_adds()

    await svc._run_filter(
        session,
        news_id=1,
        title="t",
        snippet="s",
        text="x",
    )

    llm_rows = [row for row in added if isinstance(row, LLMCall)]
    assert len(llm_rows) == 1
    assert llm_rows[0].run_id is None
