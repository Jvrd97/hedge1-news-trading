"""Unit: OpenRouterClient.synthesize — auth, parsing, cost, error paths.

Uses respx to fake the OpenRouter `/chat/completions` endpoint. The adapter
is OpenAI-compatible, so the response shape we exercise is the same as the
OpenAIClient tests; the differences this suite locks down are:
  * Authorization header = `Bearer <OPENROUTER_API_KEY>`
  * Base URL = `https://openrouter.ai/api/v1/chat/completions`
  * `model` field reflects the configured slug verbatim
  * `usage.cost` (when OpenRouter populates it) wins over token-tariff estimate
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import httpx
import pytest
import respx
from src.analysis.adapters.openrouter import OpenRouterClient
from src.analysis.schemas import PackItem
from src.shared.dto.quote import Quote

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def _quote() -> Quote:
    return Quote(
        bid=Decimal("5790.0"),
        ask=Decimal("5795.0"),
        fetched_at=datetime(2026, 5, 19, 10, 0, tzinfo=UTC),
    )


def _payload(
    *,
    direction: str = "BUY",
    cost: float | str | None = 0.0012,
    prompt_tokens: int = 1200,
    completion_tokens: int = 80,
) -> dict[str, object]:
    usage: dict[str, object] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }
    if cost is not None:
        usage["cost"] = cost
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": (
                        '{"direction": "' + direction + '", "confidence": 0.7,'
                        ' "entry_price_estimate": 5795,'
                        ' "take_profit_price": 5850,'
                        ' "stop_loss_price": 5760,'
                        ' "rationale": "round-robin test"}'
                    ),
                }
            }
        ],
        "usage": usage,
    }


@respx.mock
async def test_synthesize_sends_bearer_auth_and_target_model() -> None:
    route = respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(200, json=_payload())
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "test-key", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[
                PackItem(
                    title="Fed cuts",
                    body="snippet",
                    direction="BUY",
                    confidence=Decimal("0.7"),
                )
            ],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )

    assert result is not None
    assert result.model == "deepseek/deepseek-v4-pro"
    assert result.direction == "BUY"
    assert result.confidence == Decimal("0.7")

    assert route.called
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer test-key"
    body = request.read().decode()
    assert '"deepseek/deepseek-v4-pro"' in body


@respx.mock
async def test_synthesize_returns_none_on_5xx() -> None:
    respx.post(OPENROUTER_URL).mock(return_value=httpx.Response(503))
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "test-key", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
    assert result is None


@respx.mock
async def test_synthesize_returns_none_on_401() -> None:
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(401, json={"error": "invalid_api_key"})
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "bad-key", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
    assert result is None


async def test_synthesize_raises_when_api_key_missing() -> None:
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, None, model="deepseek/deepseek-v4-pro")
        with pytest.raises(RuntimeError, match="OPENROUTER_API_KEY"):
            await client.synthesize(
                asset="US500",
                news_items=[],
                quote=_quote(),
                bars=[],
                rsi=None,
                sma=None,
                cost_tracker=None,
            )


@respx.mock
async def test_synthesize_uses_usage_cost_when_present() -> None:
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(200, json=_payload(cost=0.0042))
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "k", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
    assert result is not None
    assert result.cost_usd == Decimal("0.0042")


@respx.mock
async def test_synthesize_falls_back_to_token_tariff_when_cost_missing() -> None:
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(
            200,
            json=_payload(cost=None, prompt_tokens=1000, completion_tokens=100),
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "k", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
    assert result is not None
    # 1000 * 3e-7 + 100 * 1.2e-6 = 0.00042
    assert result.cost_usd == Decimal("0.00042000")


@respx.mock
async def test_synthesize_coerces_invalid_direction_to_none() -> None:
    respx.post(OPENROUTER_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": (
                                '{"direction": "MAYBE", "confidence": 0.5,'
                                ' "entry_price_estimate": 1, "take_profit_price": 1,'
                                ' "stop_loss_price": 1, "rationale": "x"}'
                            ),
                        }
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )
    )
    async with httpx.AsyncClient() as http:
        client = OpenRouterClient(http, "k", model="deepseek/deepseek-v4-pro")
        result = await client.synthesize(
            asset="US500",
            news_items=[],
            quote=_quote(),
            bars=[],
            rsi=None,
            sma=None,
            cost_tracker=None,
        )
    assert result is not None
    assert result.direction == "NONE"
    assert result.confidence is None
