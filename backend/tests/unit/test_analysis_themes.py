# [review:need-review] news-themes
# summary: theme baskets are cut to the tradeable set and reach the filter and
# classifier prompts; the service threads them into both calls.
"""Thematic shocks in the stage-1 prompts.

A story that names no instrument ("an AI agent rewrote the Adobe suite") must
still pass the filter and map to a tradeable basket member. The prompts only
ever show the tradeable part of a basket.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from src.analysis.adapters.codex_cli import CodexCLIClient
from src.analysis.adapters.openai import (
    OpenAIClient,
    OpenAIFilterResult,
    _build_classifier_system_prompt,
    _build_filter_system_prompt,
)
from src.analysis.services import AnalysisServiceImpl
from src.analysis.themes import ThemePrompt, build_theme_prompts
from src.settings.repo import ConsiliumConfig, SeatConfig

pytestmark = pytest.mark.anyio

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
TRADEABLE = ("ADBE", "CRM", "GOLD")
LABELS = {"ADBE": "ADBE (Adobe Inc, SHARES)"}


@dataclass
class _StoredTheme:
    name: str
    description: str
    epics: list[str]
    direction_hint: str | None = None


AI_SOFTWARE = _StoredTheme(
    name="AI disrupts proprietary software",
    description="AI rewrites erode incumbent software moats.",
    epics=["ADBE", "NOPE", "CRM", "ADBE"],
    direction_hint="SELL",
)
UNTRADEABLE = _StoredTheme(
    name="Crypto regulation", description="SEC actions.", epics=["BTCUSD"]
)


def _themes() -> tuple[ThemePrompt, ...]:
    return build_theme_prompts([AI_SOFTWARE, UNTRADEABLE], TRADEABLE)


def test_basket_is_intersected_with_the_tradeable_set() -> None:
    prompts = _themes()

    # Unknown code dropped, duplicate collapsed, operator order kept; a theme
    # with no tradeable member disappears entirely.
    assert prompts == (
        ThemePrompt(
            name="AI disrupts proprietary software",
            description="AI rewrites erode incumbent software moats.",
            basket=("ADBE", "CRM"),
            direction_hint="SELL",
        ),
    )


def test_filter_prompt_names_the_theme_and_its_basket() -> None:
    prompt = _build_filter_system_prompt(TRADEABLE, LABELS, themes=_themes())

    assert "THEMATIC SHOCKS" in prompt
    assert "AI disrupts proprietary software" in prompt
    assert "AI rewrites erode incumbent software moats." in prompt
    assert "Basket: ADBE (Adobe Inc, SHARES), CRM." in prompt
    assert "Typical effect on the basket: SELL." in prompt
    assert "unless the story advances one of the thematic shocks" in prompt
    assert "Crypto regulation" not in prompt


def test_prompts_without_themes_are_unchanged() -> None:
    filter_prompt = _build_filter_system_prompt(TRADEABLE)
    classifier_prompt = _build_classifier_system_prompt(TRADEABLE)

    for prompt in (filter_prompt, classifier_prompt):
        assert "THEMATIC" not in prompt
        assert "thematic" not in prompt


def test_classifier_prompt_points_at_the_most_exposed_basket_member() -> None:
    prompt = _build_classifier_system_prompt(TRADEABLE, LABELS, themes=_themes())

    assert "pick ONE asset from that theme's basket" in prompt
    assert "most liquid and most directly exposed" in prompt
    assert "Basket: ADBE (Adobe Inc, SHARES), CRM." in prompt


def _chat(content: dict[str, object]) -> dict[str, object]:
    return {
        "choices": [{"message": {"role": "assistant", "content": json.dumps(content)}}],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10},
    }


def _system_prompt(route: respx.Route) -> str:
    body = json.loads(route.calls.last.request.content)
    content: str = body["messages"][0]["content"]
    return content


@respx.mock
async def test_classifier_call_carries_themes_to_the_wire() -> None:
    route = respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200, json=_chat({"asset": "ADBE", "direction": "SELL", "confidence": 0.7})
        )
    )
    async with httpx.AsyncClient() as http:
        result = await OpenAIClient(http, "k").classify_news(
            "Agent rebuilds Photoshop in Rust",
            "",
            assets=TRADEABLE,
            labels=LABELS,
            themes=_themes(),
        )

    assert result is not None
    assert result.asset == "ADBE"
    assert "AI disrupts proprietary software" in _system_prompt(route)


@respx.mock
async def test_filter_call_carries_themes_to_the_wire() -> None:
    route = respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200, json=_chat({"relevant": True, "confidence": 0.9, "impact": 0.7})
        )
    )
    async with httpx.AsyncClient() as http:
        await OpenAIClient(http, "k").classify_relevance(
            "Agent rebuilds Photoshop in Rust", "", "", assets=TRADEABLE, themes=_themes()
        )

    assert "AI disrupts proprietary software" in _system_prompt(route)


class _RecordingOpenAI:
    def __init__(self) -> None:
        self.themes_seen: list[tuple[ThemePrompt, ...]] = []

    async def classify_relevance(self, *args: Any, **kwargs: Any) -> OpenAIFilterResult:
        self.themes_seen.append(kwargs["themes"])
        return OpenAIFilterResult(
            relevant=False,
            confidence=0.9,
            impact=0.0,
            prompt_tokens=1,
            completion_tokens=1,
            cost_usd=Decimal("0"),
        )


async def test_service_threads_its_themes_into_the_filter() -> None:
    seat = SeatConfig(model="m", effort="low")
    svc = AnalysisServiceImpl(
        sessionmaker=MagicMock(),
        http=httpx.AsyncClient(),
        filter_threshold=0.4,
        daily_budget_usd=Decimal("10"),
        openai_api_key=None,
        openrouter_api_key="k",
        consilium_provider="openrouter",
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(coordinator=seat, analyst=seat, critic=seat, optimist=seat),
        veto_threshold=0.5,
        classifier_assets=TRADEABLE,
    )
    fake = _RecordingOpenAI()
    svc._openai = fake  # type: ignore[assignment]  # duck-typed stand-in for OpenAIClient
    svc.set_themes(_themes())
    session = MagicMock()
    session.commit = AsyncMock()

    await svc._run_filter(session, news_id=1, title="t", snippet="s", text="")

    assert fake.themes_seen == [_themes()]


async def test_codex_transport_carries_themes_too(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[dict[str, str]]] = []

    async def _fake_call(
        self: CodexCLIClient, messages: list[dict[str, str]], schema: dict[str, object]
    ) -> None:
        seen.append(messages)

    monkeypatch.setattr(CodexCLIClient, "_call", _fake_call)
    client = CodexCLIClient()

    await client.classify_relevance("t", "s", "x", assets=TRADEABLE, themes=_themes())
    await client.classify_news("t", "s", assets=TRADEABLE, themes=_themes())

    assert len(seen) == 2
    assert all("AI disrupts proprietary software" in m[0]["content"] for m in seen)

