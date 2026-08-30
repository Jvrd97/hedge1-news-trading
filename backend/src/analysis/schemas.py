# [review:need-review] run11-11-source-and-date-in-pack
# summary: ClassifiedNewsItem carries url/source; PackItem replaces the pack tuple
"""Pydantic schemas, clamp ranges, and OpenAI JSON schema for trade signals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from src.prices.schemas import Candle
    from src.shared.dto.quote import Quote

# Legacy seed for tests/bootstrapping. The runtime classifier asset set is
# read dynamically from `capital_com_epics.tradeable=true` by the orchestrator
# and threaded through `analysis_service_cm(classifier_assets=...)`. Keep this
# in sync with whatever the bootstrap inserts so a fresh DB still works.
CLASSIFIER_ASSETS: tuple[str, ...] = ("US500", "GOLD", "OIL_CRUDE")


@dataclass(frozen=True)
class Classification:
    """Stage-1 classifier verdict for one news item.

    `asset is None` means the classifier saw no tradeable impact — `direction`
    and `confidence` are None in that case too.
    """

    asset: str | None
    direction: str | None
    confidence: Decimal | None
    model: str
    raw_response: dict[str, Any]
    latency_ms: int
    cost_usd: Decimal
    # Verbatim `[{role, content}, ...]` array submitted to the LLM. Default
    # None so existing call sites still compile during the prompt-text
    # rollout; adapters always set it on a successful call.
    prompt_text: list[dict[str, Any]] | None = None

@dataclass(frozen=True)
class Outcome:
    """In-band result of a single analysis coroutine.

    Returned by `classify_and_persist` and `synthesize_for_asset` instead of
    `Classification | None` / `Synthesis | None`. Carries either a successful
    value plus optional filter telemetry, or a structured `error` reason —
    never raises across the public surface for LLM/IO failures (only for
    fatal DB errors per the service error matrix).

    Fields:
      - `classification` — populated by the filter+classify path on success
      - `filter` — filter-tier telemetry whenever the filter actually ran
        (None on idempotent skip)
      - `synthesis` — populated by the per-asset synth path on success
      - `error` — short, structured reason string when the coroutine failed
        in band (LLM timeout/validation/HTTP); None on success
    """

    classification: Classification | None = None
    filter: FilterOutcome | None = None
    synthesis: Synthesis | None = None
    error: str | None = None

    @classmethod
    def ok(
        cls,
        *,
        classification: Classification | None = None,
        filter: FilterOutcome | None = None,
        synthesis: Synthesis | None = None,
    ) -> Outcome:
        return cls(
            classification=classification,
            filter=filter,
            synthesis=synthesis,
        )

    @classmethod
    def fail(
        cls,
        reason: str,
        *,
        filter: FilterOutcome | None = None,
    ) -> Outcome:
        return cls(error=reason, filter=filter)


@dataclass(frozen=True)
class FilterOutcome:
    """Filter-stage telemetry for the UI drill-down (ADR-0024).

    Exposed by `AnalysisServiceImpl` as a side channel after each
    `classify_and_persist` call so the orchestrator can stamp the live
    progress feed with filter-tier metadata without changing the public
    Protocol return type.
    """

    decision: str  # "relevant" | "irrelevant" | "filter_down_fail_closed"
    model: str  # e.g. "qwen2.5:3b-instruct" or "gpt-4o-mini"
    # Certainty in the verdict — telemetry. `impact` is what `decision` is
    # gated on (run11-09); None on fail-closed rows and on models that
    # answered without the field.
    confidence: float | None
    impact: float | None = None


@dataclass(frozen=True)
class ClassifiedNewsItem:
    """One classified news item handed to the synthesizer.

    The orchestrator builds this from the in-memory results of the classifier
    fan-out (news object + Classification verdict) and groups by asset before
    calling the synthesizer.

    `published_at` is required so the synthesizer can sort the pack
    deterministically before rendering the prompt (slice 3 of
    analysis-async-parallelization) — the sort key is
    `(published_at ASC, news_id ASC)`.
    """

    news_id: int
    title: str
    snippet: str
    direction: str
    confidence: Decimal
    published_at: datetime
    # Scraped article body. None when the publisher blocked the scrape (403/404)
    # — the consilium pack falls back to `snippet` in that case.
    full_text: str | None = None
    # Article URL and the Currents `source` field, carried so the pack can name
    # a publisher (run11-11). Defaults keep the many direct constructions in
    # tests and older call sites compiling.
    url: str = ""
    source: str = ""


@dataclass(frozen=True)
class PackItem:
    """One news item as the synthesizer and the consilium seats see it.

    Replaces the `(title, body, direction, confidence)` tuple that used to
    travel from `analysis.services` into the moderator and the LLM adapters:
    the pack grew provenance fields (run11-11) and a positional tuple made
    every addition a breaking change across six test modules.

    `body` is already resolved and capped by `analysis.services` — the renderers
    never touch `full_text`/`snippet` themselves. `source` is the publisher
    domain (not the byline), `published_at` the article timestamp.
    """

    title: str
    body: str
    direction: str
    confidence: Decimal
    source: str = "(unknown source)"
    published_at: datetime | None = None

    def published_label(self) -> str:
        """Filing time as the prompt shows it, with an explicit absent marker.

        Both renderers (consilium context and the single-shot synth prompt)
        need the same string, so it lives with the data rather than being
        duplicated per adapter.
        """
        if self.published_at is None:
            return "(unknown date)"
        return self.published_at.isoformat()


@dataclass(frozen=True)
class SynthInputs:
    """Per-asset inputs the synthesizer needs in addition to the classified
    news pack: live quote + recent OHLC + indicator values.

    Returned by an orchestrator-supplied `prepare_inputs(asset)` callable in
    `run_synth_wave` so the analysis module stays oblivious to the
    Capital.com client and the prices repo (ADR-0003).
    """

    quote: Quote
    bars: list[Candle]
    rsi: Decimal | None
    sma: Decimal | None


@dataclass(frozen=True)
class Synthesis:
    """Stage-2 synthesizer verdict for one (tick, asset).

    `direction == "NONE"` means the synthesizer declined to open a position;
    in that case prices are None and no signal row is written. Otherwise the
    absolute prices populate the linked `signals` row (ADR-0023).

    `signal_id` is set by `persist_synthesis` after the `signals` row is
    inserted — None when direction is NONE or before persistence.
    """

    asset: str
    direction: str
    confidence: Decimal | None
    rationale: str | None
    entry_price_estimate: Decimal | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    quote_fetched_at: datetime | None
    model: str
    raw_response: dict[str, Any]
    latency_ms: int
    cost_usd: Decimal
    signal_id: int | None = None
    # Verbatim `[{role, content}, ...]` submitted to the LLM. Defaults None
    # so `replace(synthesis, signal_id=...)` in services keeps working;
    # adapters always set it on a successful call.
    prompt_text: list[dict[str, Any]] | None = None


# Clamp ranges — named constants so tests can import them directly
CONFIDENCE_MIN: float = 0.0
CONFIDENCE_MAX: float = 1.0
ENTRY_OFFSET_MIN: float = 0.0
ENTRY_OFFSET_MAX: float = 5.0
TAKE_PROFIT_MIN: float = 0.1
TAKE_PROFIT_MAX: float = 10.0
STOP_LOSS_MIN: float = 0.1
STOP_LOSS_MAX: float = 10.0


class Direction(StrEnum):
    BUY = "BUY"
    SELL = "SELL"
    NONE = "NONE"


class Period(StrEnum):
    """Rolling time window for AI-tab stats and call listings."""

    DAY = "24h"
    WEEK = "7d"
    MONTH = "30d"
    ALL = "all"


class TradeSignal(BaseModel):
    """Structured LLM output.

    Numeric *_pct fields are clamped by clamp_signal() after parsing and are kept
    as informational metadata. The absolute *_price fields are what downstream
    sizing/order placement actually uses (ADR-0023); they are validated for side
    and min-distance by the risk module, not clamped here. `quote_fetched_at` is
    set post-parse from the quote that was in the prompt — the LLM does not emit it.
    """

    asset: str
    direction: Direction
    confidence: float
    entry_offset_pct: float
    take_profit_pct: float
    stop_loss_pct: float
    entry_price_estimate: float
    take_profit_price: float
    stop_loss_price: float
    reasoning: str
    quote_fetched_at: datetime | None = None
    clamped: bool = False  # set to True by clamp_signal() if any field was out of range


@dataclass(frozen=True)
class SignalDTO:
    """A persisted `signals` row, handed across module boundaries (ADR-0003).

    Returned by `analysis.list_unprocessed_signals`, consumed by `risk` in 4c.
    """

    id: int
    news_id: int
    asset: str
    direction: Direction
    confidence: Decimal
    entry_offset_pct: Decimal
    take_profit_pct: Decimal
    stop_loss_pct: Decimal
    entry_price_estimate: Decimal | None
    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    reasoning: str
    clamped: bool
    quote_fetched_at: datetime | None
    processed_at: datetime | None
    created_at: datetime


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def clamp_signal(signal: TradeSignal) -> tuple[TradeSignal, bool]:
    """Return (new_signal, was_clamped) with all *_pct fields within allowed ranges.

    Absolute *_price fields are intentionally untouched — they depend on the asset
    and are validated by the risk module, not clamped to a fixed range here.
    """
    confidence = _clamp(signal.confidence, CONFIDENCE_MIN, CONFIDENCE_MAX)
    entry_offset_pct = _clamp(signal.entry_offset_pct, ENTRY_OFFSET_MIN, ENTRY_OFFSET_MAX)
    take_profit_pct = _clamp(signal.take_profit_pct, TAKE_PROFIT_MIN, TAKE_PROFIT_MAX)
    stop_loss_pct = _clamp(signal.stop_loss_pct, STOP_LOSS_MIN, STOP_LOSS_MAX)

    was_clamped = (
        confidence != signal.confidence
        or entry_offset_pct != signal.entry_offset_pct
        or take_profit_pct != signal.take_profit_pct
        or stop_loss_pct != signal.stop_loss_pct
    )
    return (
        signal.model_copy(
            update={
                "confidence": confidence,
                "entry_offset_pct": entry_offset_pct,
                "take_profit_pct": take_profit_pct,
                "stop_loss_pct": stop_loss_pct,
                "clamped": was_clamped,
            }
        ),
        was_clamped,
    )


# Sent as response_format.json_schema to the OpenAI chat completions API.
# `clamped` and `quote_fetched_at` are intentionally omitted — they are set
# post-parse, not by the LLM.
TRADE_SIGNAL_JSON_SCHEMA: dict[str, object] = {
    "name": "trade_signal",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "asset": {
                "type": "string",
                "description": "Forex pair most affected, e.g. EURUSD",
            },
            "direction": {
                "type": "string",
                "enum": ["BUY", "SELL", "NONE"],
            },
            "confidence": {
                "type": "number",
                "description": "Signal confidence 0.0-1.0",
            },
            "entry_offset_pct": {
                "type": "number",
                "description": "Entry price offset from current price, 0.0-5.0 % (informational)",
            },
            "take_profit_pct": {
                "type": "number",
                "description": "Take-profit distance from entry, 0.1-10.0 % (informational)",
            },
            "stop_loss_pct": {
                "type": "number",
                "description": "Stop-loss distance from entry, 0.1-10.0 % (informational)",
            },
            "entry_price_estimate": {
                "type": "number",
                "description": "Absolute estimated entry price, derived from the current quote",
            },
            "take_profit_price": {
                "type": "number",
                "description": "Absolute take-profit price (must be on the profitable side)",
            },
            "stop_loss_price": {
                "type": "number",
                "description": "Absolute stop-loss price (must be on the loss side)",
            },
            "reasoning": {
                "type": "string",
                "description": "One-paragraph explanation",
            },
        },
        "required": [
            "asset",
            "direction",
            "confidence",
            "entry_offset_pct",
            "take_profit_pct",
            "stop_loss_pct",
            "entry_price_estimate",
            "take_profit_price",
            "stop_loss_price",
            "reasoning",
        ],
        "additionalProperties": False,
    },
}
