# [review:need-review] news-themes
# summary: the relevance filter gates on impact; the fake client accepts `themes`
"""Run #11 let a confident clickbait headline through: the filter gated on
`confidence`, which measures how sure the model is of its own verdict, not how
much the news could move a price. These tests pin the new contract — `impact`
decides, `confidence` is recorded only."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from src.analysis.adapters.openai import (
    _FILTER_JSON_SCHEMA,
    OpenAIClient,
    OpenAIFilterResult,
    _build_filter_system_prompt,
)
from src.analysis.models import LLMCall
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig

OPENAI_URL = "https://api.openai.com/v1/chat/completions"

# Threshold the service under test gates with — kept apart from the config
# default so a recalibration there does not silently rewrite these cases.
TEST_THRESHOLD = 0.4


class _FakeOpenAI:
    """Returns a canned verdict and records the call for assertions."""

    def __init__(self, result: OpenAIFilterResult) -> None:
        self._result = result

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
        return self._result


def _verdict(*, confidence: float, impact: float | None) -> OpenAIFilterResult:
    return OpenAIFilterResult(
        relevant=True,
        confidence=confidence,
        impact=impact,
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


def _make_svc(result: OpenAIFilterResult) -> AnalysisServiceImpl:
    seat = SeatConfig(model="m", effort="low")
    svc = AnalysisServiceImpl(
        sessionmaker=MagicMock(),  # unused — _run_filter takes a session arg
        http=httpx.AsyncClient(),
        filter_threshold=TEST_THRESHOLD,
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
    svc._openai = _FakeOpenAI(result)  # type: ignore[assignment]
    return svc


def _llm_row(added: list[Any]) -> LLMCall:
    rows = [row for row in added if isinstance(row, LLMCall)]
    assert len(rows) == 1
    return rows[0]


async def test_confident_clickbait_is_dropped() -> None:
    """Acceptance criterion: a Tesla-name-dropping clickbait piece the model is
    sure about (confidence 0.85) still fails the gate on impact 0.05."""
    svc = _make_svc(_verdict(confidence=0.85, impact=0.05))
    session, _ = _make_session_capturing_adds()

    outcome, passed = await svc._run_filter(
        session,
        news_id=1,
        title="You won't believe what Elon Musk said about Tesla",
        snippet="clickbait",
        text="no market-moving content",
    )

    assert passed is False
    assert outcome.decision == "irrelevant"
    assert outcome.impact == pytest.approx(0.05)
    assert outcome.confidence == pytest.approx(0.85)


async def test_low_confidence_high_impact_passes() -> None:
    """The mirror case: the model hedges its verdict but the event is a real
    price driver. Confidence alone would have dropped this."""
    svc = _make_svc(_verdict(confidence=0.3, impact=0.9))
    session, _ = _make_session_capturing_adds()

    outcome, passed = await svc._run_filter(
        session, news_id=2, title="Fed cuts rates 50bp", snippet="", text="",
    )

    assert passed is True
    assert outcome.decision == "relevant"


async def test_impact_and_confidence_are_both_persisted() -> None:
    svc = _make_svc(_verdict(confidence=0.85, impact=0.05))
    session, added = _make_session_capturing_adds()

    await svc._run_filter(session, news_id=3, title="t", snippet="s", text="x")

    row = _llm_row(added)
    assert row.impact == Decimal("0.05")
    assert row.qwen_confidence == Decimal("0.85")
    assert row.raw_response == {
        "relevant": True,
        "confidence": 0.85,
        "impact": 0.05,
    }


async def test_missing_impact_falls_back_to_the_relevant_flag() -> None:
    """A verdict without `impact` must not silently drop every article: the
    gate degrades to the boolean the model did return, and the column stays
    NULL so the metric does not count a fabricated score."""
    svc = _make_svc(_verdict(confidence=0.1, impact=None))
    session, added = _make_session_capturing_adds()

    _, passed = await svc._run_filter(
        session, news_id=4, title="t", snippet="s", text="x",
    )

    assert passed is True
    assert _llm_row(added).impact is None


def test_filter_schema_requires_impact() -> None:
    schema = _FILTER_JSON_SCHEMA["schema"]
    assert isinstance(schema, dict)
    properties = schema["properties"]
    assert isinstance(properties, dict)
    assert "impact" in properties
    assert "impact" in schema["required"]


def test_filter_prompt_anchors_the_impact_scale() -> None:
    """Without worked anchors the model reads 0-1 as a second confidence."""
    prompt = _build_filter_system_prompt(("US500",))
    assert "impact" in prompt
    for anchor in ("0.0", "0.3", "0.5", "0.8", "1.0"):
        assert anchor in prompt


@respx.mock
async def test_adapter_survives_a_verdict_without_impact() -> None:
    """A missing field used to raise KeyError inside the fail-closed `except`,
    turning a parseable answer into a dropped article."""
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(
                                {"relevant": True, "confidence": 0.7}
                            ),
                        }
                    }
                ],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10},
            },
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_relevance(
            "t", "s", "x", assets=("US500",),
        )

    assert result is not None
    assert result.impact is None
    assert result.confidence == pytest.approx(0.7)
