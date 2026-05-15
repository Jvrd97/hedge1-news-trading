"""OpenAI GPT-4o structured-output adapter (raw httpx, no openai package)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import Decimal

import httpx

from src.analysis.schemas import TRADE_SIGNAL_JSON_SCHEMA, TradeSignal
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

_CHAT_URL = "https://api.openai.com/v1/chat/completions"
_MODEL = "gpt-4o"

# USD per token (as of 2025-H1 pricing)
COST_PER_PROMPT_TOKEN: Decimal = Decimal("0.000005")
COST_PER_COMPLETION_TOKEN: Decimal = Decimal("0.000015")

_SYSTEM_PROMPT = (
    "You are a forex trading signal analyst. Analyze the news and the current market"
    " quote, then output a structured trade signal for the forex pair most affected."
    " If there is no clear signal, set direction to NONE. You are given the live"
    " bid/ask/mid in the prompt: use them to compute absolute prices."
    " entry_price_estimate, take_profit_price and stop_loss_price MUST be absolute"
    " prices near the current quote — take_profit_price on the profitable side of the"
    " trade, stop_loss_price on the losing side. The *_pct fields are informational"
    " only: entry_offset_pct 0-5, take_profit_pct 0.1-10, stop_loss_pct 0.1-10,"
    " confidence 0-1."
)
_USER_TEMPLATE = (
    "Current market: bid={bid}, ask={ask}, mid={mid}, fetched_at={fetched_at}\n\n"
    "Title: {title}\n\nSnippet: {snippet}"
)


@dataclass
class OpenAIResult:
    signal: TradeSignal
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal


class OpenAIClient:
    def __init__(self, http: httpx.AsyncClient, api_key: str | None) -> None:
        self._http = http
        self._api_key = api_key

    async def generate_signal(
        self, title: str, snippet: str, quote: Quote
    ) -> OpenAIResult:
        """Call GPT-4o with json_schema structured output. Raises on any API error.

        The current `quote` is injected into the prompt so the LLM can emit
        absolute TP/SL/entry prices (ADR-0023). `quote.fetched_at` is stamped onto
        the parsed signal — the LLM does not produce it.
        """
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, object] = {
            "model": _MODEL,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": _USER_TEMPLATE.format(
                        bid=quote.bid,
                        ask=quote.ask,
                        mid=quote.mid(),
                        fetched_at=quote.fetched_at.isoformat(),
                        title=title,
                        snippet=snippet or "(no snippet)",
                    ),
                },
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": TRADE_SIGNAL_JSON_SCHEMA,
            },
        }
        resp = await self._http.post(_CHAT_URL, headers=headers, json=payload, timeout=60.0)
        resp.raise_for_status()
        data = resp.json()
        content: str = data["choices"][0]["message"]["content"]
        usage: dict[str, int] = data.get("usage", {})
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        cost_usd = (
            Decimal(prompt_tokens) * COST_PER_PROMPT_TOKEN
            + Decimal(completion_tokens) * COST_PER_COMPLETION_TOKEN
        )
        signal = TradeSignal(**json.loads(content))
        signal = signal.model_copy(update={"quote_fetched_at": quote.fetched_at})
        return OpenAIResult(
            signal=signal,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
        )
