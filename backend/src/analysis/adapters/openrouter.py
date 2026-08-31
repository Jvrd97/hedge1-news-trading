# [review:need-review] run11-11-source-and-date-in-pack
# summary: synthesize takes the PackItem pack instead of a four-field tuple
"""OpenRouter adapter for the secondary consilium analyst (consilium-03).

OpenRouter exposes an OpenAI-compatible `/chat/completions` endpoint, so this
client reuses the same synthesizer system prompt and JSON schema as the GPT
analyst — only the base URL, auth header, and model id differ. Will also
back the Gemini analyst in consilium-04 by swapping the `model` argument.

ADR-0013: all LLM clients live inside `src/analysis/` — never imported by
other modules.
"""

from __future__ import annotations

import json
import logging
import time
from decimal import Decimal
from typing import Any

import httpx

from src.analysis.adapters.openai import (
    _CONSENSUS_JSON_SCHEMA,
    _SYNTHESIZER_JSON_SCHEMA,
    _SYNTHESIZER_SYSTEM_PROMPT,
    _VOTE_JSON_SCHEMA,
    _VOTE_WITH_PRICES_JSON_SCHEMA,
    _format_news_pack,
    _format_ohlc,
    _format_weighted_vote,
    _post_with_429_retry,
    _prompt_messages,
    _vote_from_parsed,
    log_cached_prompt_tokens,
)
from src.analysis.concurrency import openai_semaphore
from src.analysis.consilium.schemas import ChatReply, VoteReply
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMBudgetExceededError
from src.analysis.schemas import PackItem, Synthesis
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)

_OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"

# Truncate the logged error body so a verbose upstream payload can't flood the
# logs; the OpenRouter error envelope (`{"error": {...}}`) fits well inside.
_ERROR_BODY_LOG_LIMIT = 800


def _describe_exc(exc: Exception) -> str:
    """Render an exception for the fail-closed log line. For an HTTP status
    error, append the response body — that's where OpenRouter puts the real
    reason (invalid model slug, unsupported response_format, …) which the bare
    httpx message omits.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        body = exc.response.text[:_ERROR_BODY_LOG_LIMIT]
        return f"{exc} body={body!r}"
    return str(exc)

# Fallback pricing for analysts whose OpenRouter response payload omits a
# usage-cost line item. DeepSeek pricing as of 2026-05 — cheap relative to
# gpt-5.5, kept in line with `cost_usd` accounting (ADR-0015).
_DEFAULT_PROMPT_COST_PER_TOKEN: Decimal = Decimal("0.0000003")
_DEFAULT_COMPLETION_COST_PER_TOKEN: Decimal = Decimal("0.0000012")


class OpenRouterClient:
    """Thin OpenAI-compatible client targeting OpenRouter.

    Single-consumer adapter for `analysis/` (ADR-0019). `model` is held on the
    instance so a moderator can wire one client per analyst without leaking
    the slug into every call site. Adding Gemini in consilium-04 means
    constructing a second instance with the Gemini slug.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str | None,
        *,
        model: str,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._model = model

    @property
    def model(self) -> str:
        return self._model

    async def synthesize(  # noqa: PLR0915 (mirrors OpenAIClient.synthesize shape)
        self,
        *,
        asset: str,
        news_items: list[PackItem],
        quote: Quote,
        bars: list[Candle],
        rsi: Decimal | None,
        sma: Decimal | None,
        cost_tracker: CostTracker | None = None,
    ) -> Synthesis | None:
        """Mirror of `OpenAIClient.synthesize` — same prompt, same JSON schema,
        same fail-closed shape. Returns None on any API error so the
        moderator can keep the surrounding round-robin alive.
        """
        if self._api_key is None:
            raise RuntimeError("OPENROUTER_API_KEY is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            # OpenRouter recommends these for analytics — values are not
            # privileged; the API key alone authenticates.
            "HTTP-Referer": "https://hedge1.local",
            "X-Title": "hedge1 consilium",
        }
        user_content = (
            f"Asset: {asset}\n"
            f"Quote: bid={quote.bid} ask={quote.ask} mid={quote.mid()}"
            f" fetched_at={quote.fetched_at.isoformat()}\n"
            f"RSI(14): {rsi if rsi is not None else 'n/a'}\n"
            f"SMA(20): {sma if sma is not None else 'n/a'}\n"
            f"Weighted vote (sum of classifier confidences per side):\n"
            f"  {_format_weighted_vote(news_items)}\n"
            "Recent HOUR bars (oldest first):\n"
            f"{_format_ohlc(bars)}\n\n"
            "Classified news pack:\n"
            f"{_format_news_pack(news_items)}"
        )
        messages = _prompt_messages(_SYNTHESIZER_SYSTEM_PROMPT, user_content)
        payload: dict[str, object] = {
            "model": self._model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": _SYNTHESIZER_JSON_SCHEMA,
            },
        }
        started = time.perf_counter()
        try:
            async with openai_semaphore():
                if cost_tracker is not None:
                    await cost_tracker.check_and_reserve()
                resp = await _post_with_429_retry(
                    self._http,
                    _OPENROUTER_CHAT_URL,
                    headers=headers,
                    json=payload,
                    timeout=60.0,
                )
            resp.raise_for_status()
            data = resp.json()
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except LLMBudgetExceededError:
            raise
        except Exception as exc:
            logger.warning(
                "openrouter synthesize failed for asset=%s model=%s -- fail-closed: %s",
                asset,
                self._model,
                _describe_exc(exc),
            )
            return None

        latency_ms = int((time.perf_counter() - started) * 1000)
        usage: dict[str, object] = data.get("usage", {}) or {}
        prompt_tokens = _safe_int(usage.get("prompt_tokens"))
        completion_tokens = _safe_int(usage.get("completion_tokens"))
        log_cached_prompt_tokens(self._model, usage)
        cost_usd = _extract_cost_usd(usage, prompt_tokens, completion_tokens)
        if cost_tracker is not None:
            await cost_tracker.record(cost_usd)

        raw_direction = parsed.get("direction")
        if raw_direction not in ("BUY", "SELL", "NONE"):
            logger.warning(
                "openrouter synthesize: invalid direction=%r asset=%s -- coerced to NONE",
                raw_direction,
                asset,
            )
            raw_direction = "NONE"

        def _opt_decimal(value: object) -> Decimal | None:
            if isinstance(value, (int, float)):
                return Decimal(str(value))
            return None

        if raw_direction == "NONE":
            confidence: Decimal | None = None
            entry_price: Decimal | None = None
            tp_price: Decimal | None = None
            sl_price: Decimal | None = None
        else:
            confidence = _opt_decimal(parsed.get("confidence"))
            entry_price = _opt_decimal(parsed.get("entry_price_estimate"))
            tp_price = _opt_decimal(parsed.get("take_profit_price"))
            sl_price = _opt_decimal(parsed.get("stop_loss_price"))
            if (
                confidence is None
                or entry_price is None
                or tp_price is None
                or sl_price is None
            ):
                logger.warning(
                    "openrouter synthesize: missing fields for asset=%s -- coerced to NONE",
                    asset,
                )
                raw_direction = "NONE"
                confidence = None
                entry_price = None
                tp_price = None
                sl_price = None

        rationale = parsed.get("rationale")
        if not isinstance(rationale, str):
            rationale = None

        return Synthesis(
            asset=asset,
            direction=raw_direction,
            confidence=confidence,
            rationale=rationale,
            entry_price_estimate=entry_price,
            take_profit_price=tp_price,
            stop_loss_price=sl_price,
            quote_fetched_at=quote.fetched_at,
            model=self._model,
            raw_response=parsed,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            prompt_text=messages,
        )

    async def _call(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, object] | None,
        cost_tracker: CostTracker | None,
    ) -> tuple[dict[str, Any], int, int, Decimal] | None:
        """Shared OpenRouter chat-completions call. Returns
        `(data, prompt_tokens, completion_tokens, cost_usd)` or None on error.
        """
        if self._api_key is None:
            raise RuntimeError("OPENROUTER_API_KEY is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://hedge1.local",
            "X-Title": "hedge1 consilium",
        }
        payload: dict[str, object] = {"model": self._model, "messages": messages}
        if response_format is not None:
            payload["response_format"] = response_format
        try:
            async with openai_semaphore():
                if cost_tracker is not None:
                    await cost_tracker.check_and_reserve()
                resp = await _post_with_429_retry(
                    self._http,
                    _OPENROUTER_CHAT_URL,
                    headers=headers,
                    json=payload,
                    timeout=60.0,
                )
            resp.raise_for_status()
            data = resp.json()
        except LLMBudgetExceededError:
            raise
        except Exception as exc:
            logger.warning(
                "openrouter call failed model=%s -- fail-closed: %s",
                self._model,
                _describe_exc(exc),
            )
            return None
        usage: dict[str, object] = data.get("usage", {}) or {}
        prompt_tokens = _safe_int(usage.get("prompt_tokens"))
        completion_tokens = _safe_int(usage.get("completion_tokens"))
        log_cached_prompt_tokens(self._model, usage)
        cost_usd = _extract_cost_usd(usage, prompt_tokens, completion_tokens)
        if cost_tracker is not None:
            await cost_tracker.record(cost_usd)
        return data, prompt_tokens, completion_tokens, cost_usd

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> ChatReply | None:
        """Free-form consilium chat turn (consilium-04). None on API error."""
        result = await self._call(
            messages, response_format=None, cost_tracker=cost_tracker
        )
        if result is None:
            return None
        data, prompt_tokens, completion_tokens, cost_usd = result
        content = data["choices"][0]["message"]["content"]
        return ChatReply(
            content=content if isinstance(content, str) else "",
            model=self._model,
            tokens_in=prompt_tokens,
            tokens_out=completion_tokens,
            cost_usd=cost_usd,
            raw_response=data,
            prompt_text=messages,
        )

    async def check_consensus(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> bool:
        """Coordinator early-stop probe (mirrors OpenAIClient.check_consensus):
        True when the model judges the discussion has converged. Fail-closed to
        False (keep talking) on any API error — lets a DeepSeek coordinator
        drive the loop without the GPT adapter."""
        result = await self._call(
            messages,
            response_format={
                "type": "json_schema",
                "json_schema": _CONSENSUS_JSON_SCHEMA,
            },
            cost_tracker=cost_tracker,
        )
        if result is None:
            return False
        data, _pt, _ct, _cost = result
        try:
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return False
        return bool(parsed.get("early_stop", False))

    async def final_vote(
        self,
        messages: list[dict[str, str]],
        *,
        with_prices: bool = False,
        cost_tracker: CostTracker | None = None,
    ) -> VoteReply | None:
        """Structured final verdict. Analyst/critic never emit prices, so
        `with_prices` defaults False; the param exists only to keep a uniform
        signature with OpenAIClient.final_vote. None on API error."""
        schema = (
            _VOTE_WITH_PRICES_JSON_SCHEMA if with_prices else _VOTE_JSON_SCHEMA
        )
        result = await self._call(
            messages,
            response_format={"type": "json_schema", "json_schema": schema},
            cost_tracker=cost_tracker,
        )
        if result is None:
            return None
        data, prompt_tokens, completion_tokens, cost_usd = result
        try:
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return None
        return _vote_from_parsed(
            parsed,
            model=self._model,
            tokens_in=prompt_tokens,
            tokens_out=completion_tokens,
            cost_usd=cost_usd,
            raw_response=data,
        )


def _safe_int(value: object) -> int:
    """Coerce a usage field to int — falls back to 0 for unexpected types
    so a quirky `usage` payload never crashes the synthesizer."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _extract_cost_usd(
    usage: dict[str, object], prompt_tokens: int, completion_tokens: int
) -> Decimal:
    """Read `usage.cost` if OpenRouter populated it (per-request total in USD);
    otherwise estimate from token counts against the default tariff. Either
    way the result is stamped onto `llm_calls.cost_usd` so the daily LLM cap
    (ADR-0015) keeps protecting spend.
    """
    raw_cost = usage.get("cost")
    if isinstance(raw_cost, (int, float, str)):
        try:
            return Decimal(str(raw_cost))
        except (ValueError, ArithmeticError):
            logger.warning("openrouter usage.cost unparseable: %r", raw_cost)
    return (
        Decimal(prompt_tokens) * _DEFAULT_PROMPT_COST_PER_TOKEN
        + Decimal(completion_tokens) * _DEFAULT_COMPLETION_COST_PER_TOKEN
    )
