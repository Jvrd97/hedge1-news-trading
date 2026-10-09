# [review:need-review] news-themes
# summary: filter and classifier prompts (and their client calls) take an
# optional tuple of thematic shocks mapped to tradeable baskets
"""OpenAI adapters: relevance fallback filter + stage-1 news classifier.

This module no longer drives a quote-anchored signal generator — the synthesizer
stage (split 3/3 of multi-asset-signal-binding) will reintroduce that flow.
Stage 1 picks one of CLASSIFIER_ASSETS (or NONE) and a direction; downstream
risk/execution can act on it once the synthesizer wires in prices.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from src.analysis.concurrency import openai_semaphore
from src.analysis.consilium.schemas import ChatReply, VoteReply
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMBudgetExceededError
from src.analysis.instruments import InstrumentLabels, describe_assets
from src.analysis.schemas import Classification, PackItem, Synthesis
from src.analysis.themes import ThemePrompt, classifier_theme_block, filter_theme_block
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

logger = logging.getLogger(__name__)


def log_cached_prompt_tokens(model: str, usage: dict[str, Any]) -> None:
    """Surface prompt-cache hits when the provider reports them.

    OpenAI / DeepSeek / Gemini auto-cache a stable prompt prefix (our news
    pack leads the prompt, the transcript trails it). The cached count rides in
    `usage.prompt_tokens_details.cached_tokens`; logging it lets us confirm the
    consilium is paying the discounted rate on the resent pack rather than full
    price every turn (A in the full-text plan)."""
    details = usage.get("prompt_tokens_details")
    if not isinstance(details, dict):
        return
    raw = details.get("cached_tokens")
    cached = int(raw) if isinstance(raw, (int, float)) else 0
    if cached > 0:
        logger.info("consilium prompt cache hit model=%s cached_tokens=%d", model, cached)


def _opt_float(raw: object) -> float | None:
    """Numeric JSON field or None when the model omitted it / sent a non-number.

    Structured outputs are `strict`, but a schema violation must not surface as
    a KeyError inside a fail-closed `except` — that silently drops the article
    instead of reporting a malformed field."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    return float(raw)


_CHAT_URL = "https://api.openai.com/v1/chat/completions"

# Sole filter tier — the Qwen primary was removed (unreliable in current env).
_FILTER_MODEL = "gpt-4o-mini"

# Stage-1 classifier (per /grill-me 2026-05-16). Cheap routing model — the
# expensive synthesizer (below) runs once per asset per tick instead.
_CLASSIFIER_MODEL = "gpt-4o-mini"

# Stage-2 synthesizer. Per-user memory: analysis is pinned to gpt-5.5 — this is
# intentional and tracked in MEMORY.md (project_openai_model_choice). The
# stage-2 model aggregates the classified news pack + quote + recent OHLC +
# indicators into a single absolute-price trade signal (ADR-0023, ADR-0024).
_SYNTHESIZER_MODEL = "gpt-5.5"

COST_PER_PROMPT_TOKEN_MINI: Decimal = Decimal("0.00000015")
COST_PER_COMPLETION_TOKEN_MINI: Decimal = Decimal("0.0000006")

# gpt-5.5 placeholder pricing — same order of magnitude as gpt-4o. Tracked in
# llm_calls.cost_usd so the daily-budget cap (ADR-0015) keeps protecting spend.
COST_PER_PROMPT_TOKEN_GPT55: Decimal = Decimal("0.000005")
COST_PER_COMPLETION_TOKEN_GPT55: Decimal = Decimal("0.000015")

# Per-token price by model, as `(prompt, completion)`. The filter and the
# classifier share one model, so one entry covers both.
_TARIFFS: dict[str, tuple[Decimal, Decimal]] = {
    _FILTER_MODEL: (COST_PER_PROMPT_TOKEN_MINI, COST_PER_COMPLETION_TOKEN_MINI),
    _CLASSIFIER_MODEL: (COST_PER_PROMPT_TOKEN_MINI, COST_PER_COMPLETION_TOKEN_MINI),
    _SYNTHESIZER_MODEL: (COST_PER_PROMPT_TOKEN_GPT55, COST_PER_COMPLETION_TOKEN_GPT55),
}

# An unlisted model is billed at the most expensive tariff we know. Guessing
# low is how a call walks past the ADR-0015 cap without being noticed; guessing
# high only makes the cap conservative.
_DEFAULT_TARIFF: tuple[Decimal, Decimal] = (
    COST_PER_PROMPT_TOKEN_GPT55,
    COST_PER_COMPLETION_TOKEN_GPT55,
)


def _tariff(model: str) -> tuple[Decimal, Decimal]:
    """Per-token prompt and completion price for `model`."""
    return _TARIFFS.get(model, _DEFAULT_TARIFF)


# Trim the article body before the filter call — relevance needs the gist, not
# the whole page, and this keeps token cost bounded.
_FILTER_TEXT_LIMIT = 6000


def _build_filter_system_prompt(
    assets: tuple[str, ...],
    labels: InstrumentLabels | None = None,
    *,
    themes: tuple[ThemePrompt, ...] = (),
) -> str:
    """Generated per-call from the live tradeable-epics set
    (capital_com_epics.tradeable=true). The hardcoded variant was filtering
    against US500/GOLD/OIL_CRUDE only, which silently marked news about other
    tradeable instruments (AAPL/BTCUSD/SPY/etc.) as irrelevant.

    `labels` decorates each epic with the broker's instrument name so the model
    stops guessing what a code means. `themes` lists sector/macro shocks whose
    news is relevant even when no listed name appears in it.
    """
    asset_list = describe_assets(assets, labels)
    theme_exception = (
        " — unless the story advances one of the thematic shocks below" if themes else ""
    )
    return (
        "You are a trading relevance filter. The system trades these"
        f" instruments: {asset_list}. Decide whether the news could plausibly"
        " move ANY of these in the next 1-24 hours. These are global markets"
        " — non-US news IS relevant when it affects supply, demand or risk"
        " premium for any listed instrument.\n"
        "RELEVANT examples (apply only to instruments actually in the list"
        " above): Fed/ECB/BoJ policy, rates, inflation, employment, GDP, PMI;"
        " earnings or guidance for any listed single-name stock or its direct"
        " peers/suppliers/customers; index-level moves and macro flows for"
        " listed index ETFs (SPY, QQQ, etc.); commodity supply/demand for"
        " listed commodity instruments (oil, gold, etc.) including OPEC+,"
        " inventories, central-bank buying, ETF flows, miners; crypto market"
        " structure / regulation / ETF flows / large liquidations for listed"
        " crypto instruments; geopolitics moving safe-haven or commodity"
        " premiums (Middle East, Russia/Ukraine, US-China trade, tariffs,"
        " sanctions); USD strength/weakness; sector news for industries the"
        " listed names operate in.\n"
        "IRRELEVANT: sports, celebrity, entertainment, local crime, weather,"
        " lifestyle, local infrastructure unrelated to global supply; product"
        " or earnings news about companies NOT in the list and NOT plausibly"
        f" moving any listed instrument{theme_exception}.\n"
        "Be permissive — when in doubt return relevant with moderate"
        " confidence. If the news is about a company that is a direct"
        " competitor, supplier, or customer of a listed name, lean relevant.\n"
        + filter_theme_block(themes, labels)
        + _IMPACT_SCALE
    )


# `confidence` and `impact` answer different questions and the model conflates
# them without worked anchors: run #11 passed a Tesla clickbait piece because
# the model was 0.85 sure it was nominally relevant. `impact` is the gate,
# `confidence` is telemetry only.
_IMPACT_SCALE = (
    "Return TWO independent numbers in [0, 1].\n"
    "`confidence` — how sure you are of the `relevant` verdict itself.\n"
    "`impact` — how much this specific article could move a listed"
    " instrument's price in the next 1-24 hours. Judge the news, not your"
    " own certainty. Anchors:\n"
    " 0.0 — no price effect at all: clickbait, opinion, rumour with no"
    " source, a rehash of week-old news, a listed company merely named in"
    " passing.\n"
    " 0.3 — background colour: sector commentary, analyst note, minor"
    " product news, a small supplier's results.\n"
    " 0.5 — a real but modest driver for one instrument: mid-cap guidance,"
    " a routine inventory print, a single-country PMI.\n"
    " 0.8 — a direct, dated driver: earnings or guidance from a listed name,"
    " a central-bank rate decision, an OPEC+ production change, a major"
    " sanction or tariff.\n"
    " 1.0 — market-wide shock: surprise emergency policy move, war"
    " escalation hitting energy supply, a systemic default.\n"
    "A confident verdict on a story that moves nothing is impact 0.0, not"
    " impact 0.85."
)


_FILTER_USER_TEMPLATE = "Title: {title}\n\nSnippet: {snippet}\n\nText: {text}"

_FILTER_JSON_SCHEMA: dict[str, object] = {
    "name": "relevance_verdict",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "relevant": {"type": "boolean"},
            "confidence": {
                "type": "number",
                "description": "Certainty in the `relevant` verdict, 0.0-1.0",
            },
            "impact": {
                "type": "number",
                "description": (
                    "Plausible 1-24h price effect on a listed instrument,"
                    " 0.0-1.0 — see the anchors in the system prompt"
                ),
            },
        },
        "required": ["relevant", "confidence", "impact"],
    },
}


def _build_classifier_system_prompt(
    assets: tuple[str, ...],
    labels: InstrumentLabels | None = None,
    *,
    themes: tuple[ThemePrompt, ...] = (),
) -> str:
    """System prompt is generated per-call from the live tradeable-epics set
    (capital_com_epics.tradeable=true) so adding/removing instruments doesn't
    require a code change. The LLM is told to pick strictly from `assets`.

    Each epic is rendered with its broker instrument name when known: a bare
    `BTTUSD` reads like Bitcoin, `BTTUSD (BitTorrent, CRYPTOCURRENCIES)` does
    not. The answer is still the bare epic — the JSON-schema enum enforces it.
    `themes` lets a story that names no instrument map onto a theme basket;
    the contract stays one asset per news item.
    """
    asset_list = describe_assets(assets, labels)
    epic_list = ", ".join(assets)
    return (
        "You are a trading-asset classifier. The system trades these CFDs"
        " (code followed by the instrument it actually tracks):"
        f" {asset_list}.\n"
        "For each news item, pick the SINGLE asset the news is most likely to"
        " move in the next 1-24 hours, plus a direction and a confidence.\n"
        f"  asset: one of the codes {epic_list}, or NONE if no listed asset is"
        " meaningfully affected.\n"
        "  direction: BUY or SELL (use NONE when asset=NONE).\n"
        "  confidence: 0.0-1.0.\n"
        "Match on the instrument, not on the resemblance of its code to a"
        " word in the headline.\n"
        + classifier_theme_block(themes, labels)
        + "Pick STRICTLY from the listed assets — never invent another."
    )


_CLASSIFIER_USER_TEMPLATE = "Title: {title}\n\nSnippet: {snippet}"


def _build_classifier_json_schema(assets: tuple[str, ...]) -> dict[str, object]:
    """OpenAI strict-mode schema with the asset enum scoped to the live
    tradeable set. NONE is always allowed for the no-impact case."""
    return {
        "name": "asset_classification",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "asset": {"type": "string", "enum": [*assets, "NONE"]},
                "direction": {"type": "string", "enum": ["BUY", "SELL", "NONE"]},
                "confidence": {"type": "number"},
            },
            "required": ["asset", "direction", "confidence"],
        },
    }


_SYNTHESIZER_SYSTEM_PROMPT = (
    "You are a trading synthesizer. You receive a pack of news classified as"
    " relevant to a single asset, a pre-computed weighted-vote summary of the"
    " classifier verdicts, the current bid/ask, recent hourly OHLC, and"
    " technical indicators (RSI, SMA). Decide whether to open a position and"
    " at what absolute price levels (ADR-0023).\n"
    "  direction: BUY | SELL | NONE. NONE means do not open.\n"
    "  confidence: 0.0-1.0.\n"
    "  entry_price_estimate / take_profit_price / stop_loss_price: absolute"
    " prices in the asset's quote currency. Take-profit MUST be on the"
    " profitable side, stop-loss on the loss side, both beyond a sensible"
    " spread from the current mid.\n"
    "  rationale: one short paragraph explaining the call.\n"
    "How to read the weighted vote: it is the sum of classifier confidences"
    " per side. When one side dominates (e.g. ratio >= 2:1 or absolute weight"
    " spread >= 1.0), prefer that side unless the indicators or recent price"
    " action strongly contradict it. Reserve NONE for genuinely balanced packs"
    " (roughly even BUY vs SELL weight) or when the news pack itself is weak"
    " (every item below ~0.3 confidence)."
)


_SYNTHESIZER_JSON_SCHEMA: dict[str, object] = {
    "name": "asset_synthesis",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "direction": {"type": "string", "enum": ["BUY", "SELL", "NONE"]},
            "confidence": {"type": "number"},
            "entry_price_estimate": {"type": "number"},
            "take_profit_price": {"type": "number"},
            "stop_loss_price": {"type": "number"},
            "rationale": {"type": "string"},
        },
        "required": [
            "direction",
            "confidence",
            "entry_price_estimate",
            "take_profit_price",
            "stop_loss_price",
            "rationale",
        ],
    },
}


# ── consilium-04 structured schemas ───────────────────────────────────────────

# `confidence` carries two different meanings depending on `direction`, and the
# aggregation rule reads both: on BUY/SELL it feeds the majority mean, on NONE it
# is what the critic veto is thresholded against (run11-07). Spelling that out in
# the schema is the only place every seat and every provider sees it.
_DIRECTION_DESCRIPTION = (
    "BUY or SELL to back a trade; NONE to decline — either because you see no"
    " edge, or because you found a fact that disqualifies the trade."
)
_CONFIDENCE_DESCRIPTION = (
    "0.0-1.0. On BUY/SELL: how sure you are the move happens. On NONE: how"
    " disqualifying your objection is — 0.9+ only for a concrete, verifiable"
    " fact that makes the trade wrong (stale news, wrong asset, event already"
    " priced in), not for general caution or missing information. A high NONE"
    " confidence overrides an agreeing majority and cancels the signal."
)

# Final structured vote, analyst/critic flavour (no prices).
_VOTE_JSON_SCHEMA: dict[str, object] = {
    "name": "consilium_vote",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "direction": {
                "type": "string",
                "enum": ["BUY", "SELL", "NONE"],
                "description": _DIRECTION_DESCRIPTION,
            },
            "confidence": {
                "type": "number",
                "description": _CONFIDENCE_DESCRIPTION,
            },
            "rationale": {"type": "string"},
        },
        "required": ["direction", "confidence", "rationale"],
    },
}

# Coordinator vote — GPT also emits absolute prices (PRD: GPT stays the TP/SL
# source). Reuses the synthesizer field names so persistence is unchanged.
_VOTE_WITH_PRICES_JSON_SCHEMA: dict[str, object] = {
    "name": "consilium_vote_with_prices",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "direction": {
                "type": "string",
                "enum": ["BUY", "SELL", "NONE"],
                "description": _DIRECTION_DESCRIPTION,
            },
            "confidence": {
                "type": "number",
                "description": _CONFIDENCE_DESCRIPTION,
            },
            "rationale": {"type": "string"},
            "entry_price_estimate": {"type": "number"},
            "take_profit_price": {"type": "number"},
            "stop_loss_price": {"type": "number"},
        },
        "required": [
            "direction",
            "confidence",
            "rationale",
            "entry_price_estimate",
            "take_profit_price",
            "stop_loss_price",
        ],
    },
}

# Coordinator early-stop probe.
_CONSENSUS_JSON_SCHEMA: dict[str, object] = {
    "name": "consensus_check",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {"early_stop": {"type": "boolean"}},
        "required": ["early_stop"],
    },
}


def _format_news_pack(
    items: list[PackItem],
) -> str:
    """Render the per-asset news pack into a compact, model-readable block.

    Each entry: classifier verdict, provenance (publisher domain + filing
    time), title, body. Provenance is what lets the model discount a blog
    reprint against a wire report and a stale piece against a fresh one
    (run11-11).
    """
    if not items:
        return "(no news)"
    lines: list[str] = []
    for idx, item in enumerate(items, start=1):
        lines.append(
            f"[{idx}] dir={item.direction} conf={float(item.confidence):.2f}\n"
            f"    source: {item.source} | published: {item.published_label()}\n"
            f"    title: {item.title}\n"
            f"    snippet: {item.body or '(no snippet)'}"
        )
    return "\n".join(lines)


def _format_weighted_vote(items: list[PackItem]) -> str:
    """Pre-compute the weighted vote summary so the synthesizer doesn't have
    to tally confidences across 10+ items by hand.

    `weight` is the sum of classifier confidences per side; `count` is the
    raw item count per side. The ratio line surfaces the dominance signal
    explicitly — the system prompt teaches the model how to read it.
    """
    buy_weight = sum((i.confidence for i in items if i.direction == "BUY"), start=Decimal("0"))
    sell_weight = sum((i.confidence for i in items if i.direction == "SELL"), start=Decimal("0"))
    buy_count = sum(1 for i in items if i.direction == "BUY")
    sell_count = sum(1 for i in items if i.direction == "SELL")
    total = buy_weight + sell_weight
    if total == 0:
        return "BUY: 0.00 (0 items), SELL: 0.00 (0 items) -- no directional vote"
    buy_share = float(buy_weight / total) * 100
    sell_share = float(sell_weight / total) * 100
    return (
        f"BUY: {float(buy_weight):.2f} ({buy_count} items, {buy_share:.0f}%), "
        f"SELL: {float(sell_weight):.2f} ({sell_count} items, {sell_share:.0f}%)"
    )


def _format_ohlc(bars: list[Candle]) -> str:
    """Render the last N HOUR bars as one line per bar — small enough to inline."""
    if not bars:
        return "(no bars)"
    return "\n".join(
        f"{bar.ts.isoformat()} O={bar.open} H={bar.high} L={bar.low} C={bar.close}" for bar in bars
    )


@dataclass
class OpenAIFilterResult:
    """Relevance verdict from the gpt-4o-mini fallback filter (ADR-0013)."""

    relevant: bool
    # Telemetry only since run11-09 — see `impact` below. None when the model
    # answered without the field.
    confidence: float | None
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal
    # How far the article could move a price (run11-09). This is what the
    # service gates on; `confidence` only says how sure the model is of its
    # own `relevant` verdict. None when the model answered without the field
    # — the caller degrades to `relevant` rather than dropping the article.
    impact: float | None = None
    # Verbatim `[{role, content}, ...]` array submitted to the filter. None
    # on fail-closed paths (the adapter returns None there anyway, so this
    # only carries the prompt on successful calls).
    prompt_text: list[dict[str, str]] | None = None


_RATE_LIMIT_RETRIES = 3
_RATE_LIMIT_BACKOFF_S = (1.0, 3.0, 8.0)


async def _openai_call(
    http: httpx.AsyncClient,
    api_key: str,
    *,
    model: str,
    messages: list[dict[str, str]],
    response_format: dict[str, object] | None,
    cost_tracker: CostTracker | None,
    timeout: float = 60.0,  # noqa: ASYNC109 - httpx per-request timeout
) -> tuple[dict[str, Any], int, int, Decimal] | None:
    """Shared chat-completions call, priced from `model`'s tariff.

    Returns `(data, prompt_tokens, completion_tokens, cost_usd)` or None on any
    API error (fail-closed). Honours the ADR-0015 budget guard inside the
    semaphore exactly like classify/synthesize do.
    """
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, object] = {"model": model, "messages": messages}
    if response_format is not None:
        payload["response_format"] = response_format
    try:
        async with openai_semaphore():
            if cost_tracker is not None:
                await cost_tracker.check_and_reserve()
            resp = await _post_with_429_retry(
                http, _CHAT_URL, headers=headers, json=payload, timeout=timeout
            )
        resp.raise_for_status()
        data = resp.json()
    except LLMBudgetExceededError:
        raise
    except Exception as exc:
        logger.warning("openai consilium call failed — fail-closed: %s", exc)
        return None
    usage: dict[str, Any] = data.get("usage", {}) or {}
    prompt_tokens = int(usage.get("prompt_tokens", 0))
    completion_tokens = int(usage.get("completion_tokens", 0))
    log_cached_prompt_tokens(model, usage)
    prompt_rate, completion_rate = _tariff(model)
    cost_usd = Decimal(prompt_tokens) * prompt_rate + Decimal(completion_tokens) * completion_rate
    if cost_tracker is not None:
        await cost_tracker.record(cost_usd)
    return data, prompt_tokens, completion_tokens, cost_usd


_CONFIDENCE_MAX = Decimal("1")
_PERCENT_DIVISOR = Decimal("100")


def _normalize_confidence(value: Decimal | None) -> Decimal | None:
    """Coerce a model confidence into [0, 1].

    Models are inconsistent about scale: a `0.75` and a `75` both mean "75%".
    The verdict/synthesis columns are NUMERIC(5,4) (abs < 10), so a percent-
    scale value overflows on commit and aborts the whole synth wave. Treat any
    value > 1 as a percent and rescale, then clamp."""
    if value is None:
        return None
    rescaled = value / _PERCENT_DIVISOR if value > _CONFIDENCE_MAX else value
    if rescaled < 0:
        return Decimal("0")
    return min(rescaled, _CONFIDENCE_MAX)


def _vote_from_parsed(
    parsed: dict[str, Any],
    *,
    model: str,
    tokens_in: int,
    tokens_out: int,
    cost_usd: Decimal,
    raw_response: dict[str, Any],
) -> VoteReply:
    """Build a VoteReply from a parsed structured-vote payload. A BUY/SELL
    with missing prices collapses to NONE so the aggregator never sees a
    half-formed directional vote."""
    raw_direction = parsed.get("direction")
    direction: str | None = raw_direction if raw_direction in ("BUY", "SELL") else None

    def _opt_decimal(value: object) -> Decimal | None:
        return Decimal(str(value)) if isinstance(value, (int, float)) else None

    confidence = _normalize_confidence(_opt_decimal(parsed.get("confidence")))
    rationale = parsed.get("rationale")
    if not isinstance(rationale, str):
        rationale = None
    entry = _opt_decimal(parsed.get("entry_price_estimate"))
    tp = _opt_decimal(parsed.get("take_profit_price"))
    sl = _opt_decimal(parsed.get("stop_loss_price"))
    return VoteReply(
        direction=direction,
        confidence=confidence,
        rationale=rationale,
        model=model,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        cost_usd=cost_usd,
        raw_response=raw_response,
        entry_price_estimate=entry,
        take_profit_price=tp,
        stop_loss_price=sl,
    )


def _prompt_messages(system_prompt: str, user_content: str) -> list[dict[str, str]]:
    """Build the verbatim `[{role, content}, ...]` array that the LLM saw.

    Persisted into `prompt_text` for full auditability — every new
    `llm_calls` / `news_classifications` / `asset_synthesis` row carries the
    exact messages that produced it.
    """
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


async def _post_with_429_retry(
    http: httpx.AsyncClient,
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, object],
    timeout: float,  # noqa: ASYNC109 - this is httpx.post's per-request timeout, not asyncio
) -> httpx.Response:
    """POST with exponential backoff on 429. The default openai_semaphore
    bound (5) keeps in-flight low, but bursts can still hit per-minute
    rate-limits — without a retry every burst becomes fail-closed for a
    bunch of news items at once."""
    last_resp: httpx.Response | None = None
    for attempt in range(_RATE_LIMIT_RETRIES + 1):
        resp = await http.post(url, headers=headers, json=json, timeout=timeout)
        if resp.status_code != 429:
            return resp
        last_resp = resp
        if attempt == _RATE_LIMIT_RETRIES:
            break
        delay = _RATE_LIMIT_BACKOFF_S[min(attempt, len(_RATE_LIMIT_BACKOFF_S) - 1)]
        logger.warning(
            "openai 429 rate-limit — retry %d/%d after %.1fs",
            attempt + 1,
            _RATE_LIMIT_RETRIES,
            delay,
        )
        await asyncio.sleep(delay)
    assert last_resp is not None
    return last_resp


class OpenAIClient:
    def __init__(self, http: httpx.AsyncClient, api_key: str | None) -> None:
        self._http = http
        self._api_key = api_key

    async def classify_news(
        self,
        title: str,
        snippet: str,
        *,
        assets: tuple[str, ...],
        labels: InstrumentLabels | None = None,
        cost_tracker: CostTracker | None = None,
        themes: tuple[ThemePrompt, ...] = (),
    ) -> Classification | None:
        """Stage-1 classification. Returns None on any API error (fail-closed).

        The model is constrained to `{*assets, "NONE"}` by the response JSON
        schema; an out-of-set value is rejected here as a hallucination guard.
        `assets` is the live tradeable-epics set read by the orchestrator from
        `capital_com_epics` before each tick; `labels` maps those epics to
        their broker instrument names for the prompt text only.
        """
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        if not assets:
            logger.warning("classify_news called with empty assets tuple — skipping")
            return None
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        messages = _prompt_messages(
            _build_classifier_system_prompt(assets, labels, themes=themes),
            _CLASSIFIER_USER_TEMPLATE.format(title=title, snippet=snippet or "(no snippet)"),
        )
        payload: dict[str, object] = {
            "model": _CLASSIFIER_MODEL,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": _build_classifier_json_schema(assets),
            },
        }
        started = time.perf_counter()
        try:
            async with openai_semaphore():
                # ADR-0015 budget guard inside the semaphore so the pre-flight
                # check happens at the same point as the actual HTTP send.
                # Raises LLMBudgetExceededError (infra-class) — does NOT get
                # swallowed by the fail-closed except below.
                if cost_tracker is not None:
                    await cost_tracker.check_and_reserve()
                resp = await _post_with_429_retry(
                    self._http,
                    _CHAT_URL,
                    headers=headers,
                    json=payload,
                    timeout=30.0,
                )
            resp.raise_for_status()
            data = resp.json()
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except LLMBudgetExceededError:
            raise
        except Exception as exc:
            logger.warning("openai classify_news failed — fail-closed: %s", exc)
            return None
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage: dict[str, int] = data.get("usage", {})
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        cost_usd = (
            Decimal(prompt_tokens) * COST_PER_PROMPT_TOKEN_MINI
            + Decimal(completion_tokens) * COST_PER_COMPLETION_TOKEN_MINI
        )
        if cost_tracker is not None:
            await cost_tracker.record(cost_usd)

        raw_asset = parsed.get("asset")
        raw_direction = parsed.get("direction")
        raw_confidence = parsed.get("confidence")

        # Hallucination guard: only accept asset values from the live set.
        if raw_asset == "NONE" or raw_asset not in assets:
            asset: str | None = None
            direction: str | None = None
            confidence: Decimal | None = None
        else:
            asset = raw_asset
            direction = raw_direction if raw_direction in ("BUY", "SELL") else None
            confidence = (
                Decimal(str(raw_confidence)) if isinstance(raw_confidence, (int, float)) else None
            )
            if direction is None or confidence is None:
                # Unusable verdict — collapse to NONE rather than persist garbage.
                asset = None
                direction = None
                confidence = None

        return Classification(
            asset=asset,
            direction=direction,
            confidence=confidence,
            model=_CLASSIFIER_MODEL,
            raw_response=parsed,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            prompt_text=messages,
        )

    async def synthesize(  # noqa: PLR0915 (response parsing + cost guard live together by design)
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
        """Stage-2 synthesis for one asset. Returns None on any API error
        (fail-closed, same shape as classify_news).

        `news_items` carries the classified pack `analysis.services` built for
        this asset in the current tick — body, verdict and provenance already
        resolved. `quote_fetched_at` on the returned Synthesis mirrors the
        passed quote — the LLM does not emit it.
        """
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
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
            "model": _SYNTHESIZER_MODEL,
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
                    _CHAT_URL,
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
                "openai synthesize failed for asset=%s — fail-closed: %s",
                asset,
                exc,
            )
            return None
        latency_ms = int((time.perf_counter() - started) * 1000)
        usage: dict[str, int] = data.get("usage", {})
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        cost_usd = (
            Decimal(prompt_tokens) * COST_PER_PROMPT_TOKEN_GPT55
            + Decimal(completion_tokens) * COST_PER_COMPLETION_TOKEN_GPT55
        )
        if cost_tracker is not None:
            await cost_tracker.record(cost_usd)

        raw_direction = parsed.get("direction")
        if raw_direction not in ("BUY", "SELL", "NONE"):
            logger.warning(
                "synthesize: invalid direction=%r for asset=%s -- coerced to NONE",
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
            if confidence is None or entry_price is None or tp_price is None or sl_price is None:
                # Unusable verdict — collapse to NONE rather than persist garbage.
                logger.warning(
                    "synthesize: BUY/SELL with missing fields for asset=%s -- coerced to NONE",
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
            model=_SYNTHESIZER_MODEL,
            raw_response=parsed,
            latency_ms=latency_ms,
            cost_usd=cost_usd,
            prompt_text=messages,
        )

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        cost_tracker: CostTracker | None = None,
    ) -> ChatReply | None:
        """Free-form consilium chat turn (consilium-04). Returns None on any
        API error (fail-closed) so the moderator can degrade gracefully."""
        return await self.complete_text(
            messages, model=_SYNTHESIZER_MODEL, cost_tracker=cost_tracker
        )

    async def complete_text(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        cost_tracker: CostTracker | None = None,
    ) -> ChatReply | None:
        """One free-form completion on an explicitly named model.

        The same call `chat()` makes, with the model chosen by the caller
        instead of pinned to the synthesizer. It exists for the read-only
        summaries that live outside the trading path — the self-report
        narrative first — whose model is runtime configuration, not a
        pipeline constant. Fail-closed like every other adapter method.
        """
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        result = await _openai_call(
            self._http,
            self._api_key,
            model=model,
            messages=messages,
            response_format=None,
            cost_tracker=cost_tracker,
        )
        if result is None:
            return None
        data, prompt_tokens, completion_tokens, cost_usd = result
        content = data["choices"][0]["message"]["content"]
        return ChatReply(
            content=content if isinstance(content, str) else "",
            model=model,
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
        """Coordinator early-stop probe: True when GPT judges the discussion
        has converged. Fail-closed to False (keep talking) on any error."""
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        result = await _openai_call(
            self._http,
            self._api_key,
            model=_SYNTHESIZER_MODEL,
            messages=messages,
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
        except json.JSONDecodeError, KeyError, TypeError:
            return False
        return bool(parsed.get("early_stop", False))

    async def final_vote(
        self,
        messages: list[dict[str, str]],
        *,
        with_prices: bool,
        cost_tracker: CostTracker | None = None,
    ) -> VoteReply | None:
        """Structured final verdict. `with_prices` makes GPT (coordinator)
        also emit absolute entry/TP/SL — the PRD keeps GPT as the price source.
        Returns None on API error."""
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        schema = _VOTE_WITH_PRICES_JSON_SCHEMA if with_prices else _VOTE_JSON_SCHEMA
        result = await _openai_call(
            self._http,
            self._api_key,
            model=_SYNTHESIZER_MODEL,
            messages=messages,
            response_format={"type": "json_schema", "json_schema": schema},
            cost_tracker=cost_tracker,
        )
        if result is None:
            return None
        data, prompt_tokens, completion_tokens, cost_usd = result
        try:
            parsed = json.loads(data["choices"][0]["message"]["content"])
        except json.JSONDecodeError, KeyError, TypeError:
            return None
        return _vote_from_parsed(
            parsed,
            model=_SYNTHESIZER_MODEL,
            tokens_in=prompt_tokens,
            tokens_out=completion_tokens,
            cost_usd=cost_usd,
            raw_response=data,
        )

    async def classify_relevance(
        self,
        title: str,
        snippet: str,
        text: str,
        *,
        assets: tuple[str, ...],
        labels: InstrumentLabels | None = None,
        cost_tracker: CostTracker | None = None,
        themes: tuple[ThemePrompt, ...] = (),
    ) -> OpenAIFilterResult | None:
        """gpt-4o-mini relevance filter (sole filter tier — Qwen removed).
        `assets` is the live tradeable-epics set; the system prompt is built
        from it (decorated with `labels`, the broker instrument names) so the
        filter knows what universe to judge relevance against.
        Returns None on any API error (fail-closed) so the caller can decide
        what to do."""
        if self._api_key is None:
            logger.warning("openai filter unavailable — no API key")
            return None
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        messages = _prompt_messages(
            _build_filter_system_prompt(assets, labels, themes=themes),
            _FILTER_USER_TEMPLATE.format(
                title=title,
                snippet=snippet or "(no snippet)",
                text=text[:_FILTER_TEXT_LIMIT] or "(no text)",
            ),
        )
        payload: dict[str, object] = {
            "model": _FILTER_MODEL,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": _FILTER_JSON_SCHEMA,
            },
        }
        try:
            async with openai_semaphore():
                if cost_tracker is not None:
                    await cost_tracker.check_and_reserve()
                resp = await _post_with_429_retry(
                    self._http,
                    _CHAT_URL,
                    headers=headers,
                    json=payload,
                    timeout=30.0,
                )
            resp.raise_for_status()
            data = resp.json()
            parsed = json.loads(data["choices"][0]["message"]["content"])
            usage: dict[str, int] = data.get("usage", {})
            prompt_tokens = int(usage.get("prompt_tokens", 0))
            completion_tokens = int(usage.get("completion_tokens", 0))
            cost_usd = (
                Decimal(prompt_tokens) * COST_PER_PROMPT_TOKEN_MINI
                + Decimal(completion_tokens) * COST_PER_COMPLETION_TOKEN_MINI
            )
            if cost_tracker is not None:
                await cost_tracker.record(cost_usd)
            # Read through `.get()`: a missing key would raise KeyError inside
            # the fail-closed `except` below, turning a perfectly parseable
            # verdict into a dropped article.
            impact = _opt_float(parsed.get("impact"))
            if impact is None:
                logger.warning(
                    "openai filter answered without impact — gating on"
                    " `relevant` alone for news=%r",
                    title,
                )
            return OpenAIFilterResult(
                relevant=bool(parsed["relevant"]),
                confidence=_opt_float(parsed.get("confidence")),
                impact=impact,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                prompt_text=messages,
            )
        except LLMBudgetExceededError:
            raise
        except Exception as exc:
            logger.warning("openai filter fallback failed — fail-closed: %s", exc)
            return None

    async def suggest_keywords_for_epic(self, epic: str, *, label: str | None = None) -> str:
        """Ask gpt-5.5 for a comma-separated keyword string suitable for
        feeding to Currents API's `keywords` query param. Returns the raw
        string. Raises on API failure — this is an interactive admin call,
        not part of the trading hot path, so we surface errors to the UI.

        `label` is the epic decorated with the broker instrument name; without
        it the model guesses the underlying from the code and produces
        keywords for the wrong asset.
        """
        if self._api_key is None:
            raise RuntimeError("OpenAI API key is not configured")
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        system = (
            "You generate search keywords for the Currents News API. Given a"
            " Capital.com epic (a tradeable instrument code, optionally"
            " followed by the instrument name and asset class in"
            " parentheses — trust the name over the code), return a short"
            " comma-separated list of 3-6 English keywords/phrases that"
            " maximize recall of news articles likely to move that instrument"
            " over the next 1-24 hours. Prefer the instrument's common name,"
            " its ticker, the underlying asset, and 1-2 macro drivers."
            " No prose, no quotes, no explanations."
        )
        payload: dict[str, object] = {
            "model": _SYNTHESIZER_MODEL,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": f"Epic: {label or epic}"},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "keywords_suggestion",
                    "strict": True,
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"keywords": {"type": "string"}},
                        "required": ["keywords"],
                    },
                },
            },
        }
        async with openai_semaphore():
            resp = await _post_with_429_retry(
                self._http,
                _CHAT_URL,
                headers=headers,
                json=payload,
                timeout=30.0,
            )
        resp.raise_for_status()
        data = resp.json()
        parsed = json.loads(data["choices"][0]["message"]["content"])
        return str(parsed["keywords"]).strip()
