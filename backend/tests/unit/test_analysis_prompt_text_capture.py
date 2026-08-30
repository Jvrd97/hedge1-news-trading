"""Unit: LLM adapters capture the verbatim prompt into `prompt_text`.

Each adapter call that succeeds must return the exact `[{role, content}, ...]`
messages array it sent, so the persistence layer can store it for audit. The
filter's fail-closed path returns None (no prompt to record) — covered too.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import respx
from src.analysis.adapters.openai import OpenAIClient
from src.analysis.adapters.openrouter import OpenRouterClient
from src.analysis.schemas import PackItem
from src.shared.dto.quote import Quote

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def _quote() -> Quote:
    return Quote(
        bid=Decimal("5790"),
        ask=Decimal("5795"),
        fetched_at=datetime(2026, 5, 19, 10, 0, tzinfo=UTC),
    )


def _chat_response(content: dict[str, object]) -> dict[str, object]:
    return {
        "choices": [
            {"message": {"role": "assistant", "content": json.dumps(content)}}
        ],
        "usage": {"prompt_tokens": 50, "completion_tokens": 10},
    }


@respx.mock
async def test_classify_news_captures_system_and_user_prompt() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200,
            json=_chat_response(
                {"asset": "US500", "direction": "BUY", "confidence": 0.8}
            ),
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_news(
            "Fed cuts rates", "snippet", assets=("US500",)
        )

    assert result is not None
    assert result.prompt_text is not None
    roles = [m["role"] for m in result.prompt_text]
    assert roles == ["system", "user"]
    # The user message carries the title verbatim.
    assert "Fed cuts rates" in result.prompt_text[1]["content"]


@respx.mock
async def test_classify_relevance_captures_prompt_on_success() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200, json=_chat_response({"relevant": True, "confidence": 0.9})
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_relevance(
            "title", "snippet", "body text", assets=("US500",)
        )

    assert result is not None
    assert result.prompt_text is not None
    assert [m["role"] for m in result.prompt_text] == ["system", "user"]


@respx.mock
async def test_classify_relevance_returns_none_on_failure_no_prompt() -> None:
    respx.post(OPENAI_URL).mock(return_value=httpx.Response(500))
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.classify_relevance(
            "title", "snippet", "body", assets=("US500",)
        )
    assert result is None


@respx.mock
async def test_synthesize_captures_prompt() -> None:
    respx.post(OPENAI_URL).mock(
        return_value=httpx.Response(
            200,
            json=_chat_response(
                {
                    "direction": "BUY",
                    "confidence": 0.7,
                    "entry_price_estimate": 5795,
                    "take_profit_price": 5850,
                    "stop_loss_price": 5760,
                    "rationale": "x",
                }
            ),
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenAIClient(http, "k")
        result = await client.synthesize(
            asset="US500",
            news_items=[
                PackItem(
                    title="t", body="s", direction="BUY", confidence=Decimal("0.7")
                )
            ],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
        )

    assert result is not None
    assert result.prompt_text is not None
    assert [m["role"] for m in result.prompt_text] == ["system", "user"]
    assert "US500" in result.prompt_text[1]["content"]


@respx.mock
async def test_openrouter_synthesize_captures_prompt() -> None:
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(
            200,
            json=_chat_response(
                {
                    "direction": "SELL",
                    "confidence": 0.6,
                    "entry_price_estimate": 5795,
                    "take_profit_price": 5750,
                    "stop_loss_price": 5830,
                    "rationale": "y",
                }
            ),
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "k", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[
                PackItem(
                    title="t", body="s", direction="SELL", confidence=Decimal("0.6")
                )
            ],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
        )

    assert result is not None
    assert result.prompt_text is not None
    assert [m["role"] for m in result.prompt_text] == ["system", "user"]
