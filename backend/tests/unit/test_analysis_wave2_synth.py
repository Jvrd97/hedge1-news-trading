"""Unit tests for analysis slice 3: stage-2 synth wave gather.

Three focused checks (no DB, no httpx — adapters are swapped on the service
instance with counting/capturing fakes):

  - `synthesize_for_asset` sorts `classified_items` by (published_at, news_id)
    before rendering the prompt — two shuffled inputs produce byte-identical
    `news_items` tuples handed to the OpenAI adapter.
  - `run_synth_wave` fans assets out in a single `asyncio.gather` — peak
    observed in-flight count exceeds 1 for a 3-asset wave.
  - `run_synth_wave` reports per-asset in-flight visibility via the
    `on_start` / `on_complete` observer hooks while the synth coroutine is
    paused mid-call.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.analysis.schemas import (
    ClassifiedNewsItem,
    Outcome,
    Synthesis,
    SynthInputs,
)
from src.analysis.services import AnalysisServiceImpl
from src.prices.schemas import Candle
from src.shared.dto.quote import Quote

pytestmark = pytest.mark.asyncio


def _make_svc(sessionmaker: Any) -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        http=httpx.AsyncClient(),
        ollama_url="http://localhost:11434",
        qwen_model="fake-qwen",
        qwen_threshold=0.5,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key=None,
        classifier_assets=("US500", "GOLD", "OIL_CRUDE"),
    )


def _item(news_id: int, published_at: datetime) -> ClassifiedNewsItem:
    return ClassifiedNewsItem(
        news_id=news_id,
        title=f"title {news_id}",
        snippet=f"snippet {news_id}",
        direction="BUY",
        confidence=Decimal("0.7"),
        published_at=published_at,
    )


def _quote() -> Quote:
    return Quote(
        bid=Decimal("100"),
        ask=Decimal("101"),
        fetched_at=datetime(2026, 5, 16, 12, 0, tzinfo=UTC),
    )


def _bars() -> list[Candle]:
    return []


# ── prompt-determinism (the sort) ─────────────────────────────────────────


async def test_synth_prompt_news_items_sorted_by_published_at_news_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two shuffled inputs produce byte-identical `news_items` handed to the
    OpenAI synthesizer adapter (proving the sort happens inside
    `synthesize_for_asset`)."""
    sm = async_sessionmaker()
    svc = _make_svc(sm)

    captured: list[list[tuple[str, str, str, Decimal]]] = []

    class _CapturingOpenAI:
        async def synthesize(
            self,
            *,
            asset: str,
            news_items: list[tuple[str, str, str, Decimal]],
            quote: Quote,
            bars: list[Candle],
            rsi: Decimal | None,
            sma: Decimal | None,
            cost_tracker: object | None = None,
        ) -> Synthesis | None:
            captured.append(list(news_items))
            return None  # fail-closed path skips DB persist

    svc._openai = _CapturingOpenAI()  # type: ignore[assignment]

    t1 = datetime(2026, 5, 16, 9, 0, tzinfo=UTC)
    t2 = datetime(2026, 5, 16, 10, 0, tzinfo=UTC)
    t3 = datetime(2026, 5, 16, 10, 0, tzinfo=UTC)  # ties with t2 — broken by id
    a = _item(news_id=10, published_at=t1)
    b = _item(news_id=20, published_at=t2)
    c = _item(news_id=15, published_at=t3)

    await svc.synthesize_for_asset(
        tick_id=1,
        asset="US500",
        classified_items=[a, b, c],
        quote=_quote(),
        bars=_bars(),
        rsi=None,
        sma=None,
    )
    await svc.synthesize_for_asset(
        tick_id=1,
        asset="US500",
        classified_items=[c, a, b],  # shuffled
        quote=_quote(),
        bars=_bars(),
        rsi=None,
        sma=None,
    )

    assert captured[0] == captured[1]
    # Expected canonical order: a (earliest), then c (id 15 < 20 at same ts), then b.
    assert [t[0] for t in captured[0]] == ["title 10", "title 15", "title 20"]


# ── wave2 gather parallelism + in-flight observation ──────────────────────


async def test_run_synth_wave_runs_assets_in_parallel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """3 assets fan out in a single gather — peak in-flight count > 1."""
    sm = async_sessionmaker()
    svc = _make_svc(sm)

    in_flight = 0
    peak = 0
    lock = asyncio.Lock()

    async def fake_synthesize_for_asset(**kwargs: Any) -> Outcome:
        nonlocal in_flight, peak
        async with lock:
            in_flight += 1
            peak = max(peak, in_flight)
        try:
            await asyncio.sleep(0.02)
        finally:
            async with lock:
                in_flight -= 1
        return Outcome.ok()

    monkeypatch.setattr(svc, "synthesize_for_asset", fake_synthesize_for_asset)

    async def prepare(asset: str) -> SynthInputs:
        return SynthInputs(quote=_quote(), bars=[], rsi=None, sma=None)

    t = datetime(2026, 5, 16, 9, 0, tzinfo=UTC)
    classifications = {
        "US500": [_item(1, t)],
        "GOLD": [_item(2, t)],
        "OIL_CRUDE": [_item(3, t)],
    }
    await svc.run_synth_wave(
        tick_id=1,
        classifications_by_asset=classifications,
        prepare_inputs=prepare,
    )

    assert peak >= 2, f"wave did not actually parallelize (peak={peak})"


async def test_run_synth_wave_in_flight_observer_visibility(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The `on_start` / `on_complete` hooks fire around the synth call —
    while the synth coroutine is paused mid-call, the asset is reported as
    in-flight by the observer; once it resolves, it is removed."""
    sm = async_sessionmaker()
    svc = _make_svc(sm)

    in_flight: set[str] = set()
    started: list[str] = []
    completed: list[str] = []

    def _on_start(asset: str) -> None:
        in_flight.add(asset)
        started.append(asset)

    def _on_complete(
        asset: str, outcome: Outcome, inputs: SynthInputs | None
    ) -> None:
        in_flight.discard(asset)
        completed.append(asset)

    # Hold the GOLD coroutine inside synth until released — meanwhile assert
    # the observer sees it.
    release_gold = asyncio.Event()
    snapshot_when_gold_in_flight: set[str] = set()

    async def fake_synthesize_for_asset(**kwargs: Any) -> Outcome:
        asset = kwargs["asset"]
        if asset == "GOLD":
            # Capture the live in-flight snapshot from inside the paused call.
            snapshot_when_gold_in_flight.update(in_flight)
            await release_gold.wait()
        return Outcome.ok()

    monkeypatch.setattr(svc, "synthesize_for_asset", fake_synthesize_for_asset)

    async def prepare(asset: str) -> SynthInputs:
        return SynthInputs(quote=_quote(), bars=[], rsi=None, sma=None)

    t = datetime(2026, 5, 16, 9, 0, tzinfo=UTC)
    classifications = {
        "GOLD": [_item(1, t)],
        "US500": [_item(2, t)],
    }
    wave = asyncio.create_task(
        svc.run_synth_wave(
            tick_id=1,
            classifications_by_asset=classifications,
            prepare_inputs=prepare,
            on_start=_on_start,
            on_complete=_on_complete,
        )
    )
    # Give the wave a chance to fan out and pause on the GOLD coroutine.
    for _ in range(50):
        if "GOLD" in snapshot_when_gold_in_flight:
            break
        await asyncio.sleep(0.01)
    assert "GOLD" in snapshot_when_gold_in_flight
    release_gold.set()
    await wave

    assert set(started) == {"GOLD", "US500"}
    assert set(completed) == {"GOLD", "US500"}
    assert in_flight == set()


async def test_run_synth_wave_skips_when_prepare_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`prepare_inputs` returning None surfaces as an `Outcome.fail(...)` for
    the asset without invoking the synthesizer (broker quote down ≠ poison
    the rest of the wave)."""
    sm = async_sessionmaker()
    svc = _make_svc(sm)

    synth_calls: list[str] = []

    async def fake_synthesize_for_asset(**kwargs: Any) -> Outcome:
        synth_calls.append(kwargs["asset"])
        return Outcome.ok()

    monkeypatch.setattr(svc, "synthesize_for_asset", fake_synthesize_for_asset)

    async def prepare(asset: str) -> SynthInputs | None:
        if asset == "GOLD":
            return None
        return SynthInputs(quote=_quote(), bars=[], rsi=None, sma=None)

    t = datetime(2026, 5, 16, 9, 0, tzinfo=UTC)
    classifications = {
        "GOLD": [_item(1, t)],
        "US500": [_item(2, t)],
    }
    outcomes = await svc.run_synth_wave(
        tick_id=1,
        classifications_by_asset=classifications,
        prepare_inputs=prepare,
    )

    assert synth_calls == ["US500"]
    assert outcomes["GOLD"].error == "synth_inputs_unavailable"
    assert outcomes["US500"].error is None
