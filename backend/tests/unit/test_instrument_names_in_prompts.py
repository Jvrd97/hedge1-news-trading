# [review:need-review] run11-01-epic-instrument-names
# summary: instrument names reach the filter/classifier/keyword/consilium prompts
"""Epic codes alone are ambiguous to the LLM (BTTUSD read as Bitcoin). Every
prompt that lists the tradeable set must carry the broker's instrument name."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
import respx
from src.analysis.adapters.openai import OpenAIClient
from src.analysis.consilium.moderator import _render_context
from src.analysis.instruments import describe_assets, format_instrument_label
from src.shared.dto.quote import Quote

pytestmark = pytest.mark.anyio

OPENAI_URL = "https://api.openai.com/v1/chat/completions"

LABELS = {"BTTUSD": "BTTUSD (BitTorrent, CRYPTOCURRENCIES)"}


def _chat_response(content: dict[str, object]) -> dict[str, object]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": json.dumps(content)}}
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10},
    }


def test_format_instrument_label_falls_back_to_bare_epic() -> None:
    assert format_instrument_label("BTTUSD", None, None) == "BTTUSD"
    assert (
        format_instrument_label("BTTUSD", "BitTorrent", "CRYPTOCURRENCIES")
        == "BTTUSD (BitTorrent, CRYPTOCURRENCIES)"
    )
    assert format_instrument_label("GOLD", "Gold", None) == "GOLD (Gold)"


def test_describe_assets_uses_labels_when_present() -> None:
    assert describe_assets(("BTTUSD",), LABELS) == "BTTUSD (BitTorrent, CRYPTOCURRENCIES)"
    assert describe_assets(("BTTUSD",), None) == "BTTUSD"
    assert describe_assets((), LABELS) == "(none configured)"


@respx.mock
async def test_classifier_prompt_carries_instrument_name() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200,
            json=_chat_response(
                {"asset": "BTTUSD", "direction": "BUY", "confidence": 0.8}
            ),
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_news(
            "Bitcoin rallies", "snippet", assets=("BTTUSD",), labels=LABELS
        )

    assert result is not None
    assert result.prompt_text is not None
    system = result.prompt_text[0]["content"]
    assert "BitTorrent" in system
    # The JSON-schema enum stays on bare epics — the label is prompt text only.
    request = respx.calls.last.request
    payload = json.loads(request.content)
    enum = payload["response_format"]["json_schema"]["schema"]["properties"]["asset"][
        "enum"
    ]
    assert enum == ["BTTUSD", "NONE"]


@respx.mock
async def test_filter_prompt_carries_instrument_name() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200, json=_chat_response({"relevant": True, "confidence": 0.9})
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_relevance(
            "title", "snippet", "body", assets=("BTTUSD",), labels=LABELS
        )

    assert result is not None
    assert result.prompt_text is not None
    assert "BitTorrent" in result.prompt_text[0]["content"]


@respx.mock
async def test_keyword_suggestion_prompt_carries_instrument_name() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200, json=_chat_response({"keywords": "bittorrent, btt"})
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        await client.suggest_keywords_for_epic(
            "BTTUSD", label="BTTUSD (BitTorrent, CRYPTOCURRENCIES)"
        )

    payload = json.loads(respx.calls.last.request.content)
    user = payload["messages"][1]["content"]
    assert "BitTorrent" in user


def test_consilium_context_carries_instrument_name() -> None:
    quote = Quote(
        bid=Decimal("1"),
        ask=Decimal("2"),
        fetched_at=datetime(2026, 8, 30, tzinfo=UTC),
    )
    context = _render_context(
        "BTTUSD",
        [],
        quote,
        None,
        None,
        None,
        asset_label="BTTUSD (BitTorrent, CRYPTOCURRENCIES)",
    )
    assert "BitTorrent" in context
