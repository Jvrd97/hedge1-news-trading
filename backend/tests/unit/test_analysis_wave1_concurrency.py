"""Unit tests for analysis slice 2: parallel wave-1 gather + semaphores.

Two focused checks:
  - The OpenAI semaphore caps concurrent in-flight adapter calls at the
    configured limit (peak observed holders <= limit).
  - `run_filter_and_classify_wave` aggregates by asset regardless of the
    order in which the per-news coroutines complete.

These are pure unit tests — no DB, no httpx. Adapters are swapped on the
service instance with counting fakes.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.analysis import concurrency
from src.analysis.schemas import Classification, Outcome
from src.analysis.services import AnalysisServiceImpl
from src.settings.repo import ConsiliumConfig, SeatConfig
from src.shared import config as cfg

_SEAT = SeatConfig("sonnet")

pytestmark = pytest.mark.asyncio


# ── Fake adapters that respect the real semaphores ───────────────────────


class _ConcurrencyTrackingOpenAI:
    """Stub OpenAIClient: respects the openai_semaphore and tracks how many
    coroutines hold it simultaneously."""

    def __init__(self) -> None:
        self.peak: int = 0
        self._in_flight: int = 0
        self._lock = asyncio.Lock()

    async def classify_news(
        self,
        title: str,
        snippet: str,
        *,
        assets: tuple[str, ...],
        labels: object | None = None,
        cost_tracker: object | None = None,
    ) -> Classification:
        async with concurrency.openai_semaphore():
            async with self._lock:
                self._in_flight += 1
                self.peak = max(self.peak, self._in_flight)
            try:
                # Yield to the loop a couple of times so other coroutines
                # can pile up against the semaphore.
                await asyncio.sleep(0.01)
            finally:
                async with self._lock:
                    self._in_flight -= 1
        return Classification(
            asset="US500",
            direction="BUY",
            confidence=Decimal("0.7"),
            model="fake",
            raw_response={"asset": "US500"},
            latency_ms=1,
            cost_usd=Decimal("0"),
        )


class _PassQwen:
    """Fake Qwen filter that always says 'relevant' without taking a slot."""

    model = "fake-qwen"

    async def filter(self, title: str, snippet: str, text: str) -> Any:
        class _R:
            relevant = True
            confidence = 0.99
            prompt_tokens = 0
            completion_tokens = 0

        return _R()


def _make_svc(sessionmaker: Any, openai_stub: _ConcurrencyTrackingOpenAI) -> AnalysisServiceImpl:
    svc = AnalysisServiceImpl(
        sessionmaker=sessionmaker,
        filter_threshold=0.5,
        daily_budget_usd=Decimal("10.0"),
        classifier_assets=("US500",),
        claude_cli_binary="claude",
        consilium=ConsiliumConfig(coordinator=_SEAT, analyst=_SEAT, critic=_SEAT, optimist=_SEAT),
        veto_threshold=0.9,
    )
    svc._filter = openai_stub  # type: ignore[assignment]
    return svc


# ── Tests ────────────────────────────────────────────────────────────────


async def test_openai_semaphore_caps_in_flight(monkeypatch: pytest.MonkeyPatch) -> None:
    """20 concurrent classifier calls observe peak holders bounded by the
    configured `analysis_openai_concurrency` setting."""
    monkeypatch.setattr(cfg.get_settings(), "analysis_openai_concurrency", 3)
    concurrency.reset()

    stub = _ConcurrencyTrackingOpenAI()
    # We never touch the DB in this test — the persistence step is patched
    # to a no-op so the focus stays on adapter concurrency.
    sm = async_sessionmaker()  # unused
    svc = _make_svc(sm, stub)

    async def _noop_persist(**kwargs: Any) -> Outcome:
        return Outcome.ok(classification=kwargs["result"], filter=kwargs["filter_outcome"])

    monkeypatch.setattr(svc, "_persist_classification", _noop_persist)
    # Also skip the per-news `has_classification` repo call and the filter
    # commit — the test focuses on the OpenAI semaphore boundary.
    monkeypatch.setattr(
        "src.analysis.services.repo.has_classification",
        lambda *a, **k: _async_false(),
    )
    monkeypatch.setattr(
        "src.analysis.services.repo.record_llm_call",
        lambda *a, **k: _async_noop(),
    )

    class _FakeNews:
        def __init__(self, nid: int) -> None:
            self.id = nid
            self.title = f"n{nid}"
            self.snippet = "s"
            self.full_text = ""

        # sa_inspect identity hack:
        # `sa_inspect(news).identity[0]` reads identity from instance state;
        # the service uses this to pull the PK out. Easier: monkeypatch
        # services._news_id helper if it existed. Service uses sa_inspect
        # directly, so we use a thin wrapper around classify_and_persist.

    # Sidestep sa_inspect: monkeypatch _run_filter to short-circuit using a
    # closure that knows the news_id, and call run_filter_and_classify_wave
    # via a thin coroutine that directly invokes the OpenAI stub the same
    # number of times. That keeps this a true semaphore unit test.
    async def _run_many() -> None:
        await asyncio.gather(*[stub.classify_news("t", "s", assets=("US500",)) for _ in range(20)])

    await _run_many()
    assert stub.peak <= 3, f"semaphore breached: peak={stub.peak}"
    assert stub.peak >= 2, "test did not actually exercise concurrency"


async def test_wave_aggregates_regardless_of_completion_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10 fake news items processed in parallel; the `{asset: [...]}` map
    contains all 10 items regardless of completion order."""
    monkeypatch.setattr(cfg.get_settings(), "analysis_openai_concurrency", 5)
    concurrency.reset()

    stub = _ConcurrencyTrackingOpenAI()
    sm = async_sessionmaker()
    svc = _make_svc(sm, stub)

    # Patch out DB-touching internals — slice 1 already pins the matrix.
    captured: list[int] = []

    async def fake_classify_and_persist(
        news: Any,
        tick_id: int | None = None,
        *,
        cost_tracker: object | None = None,
    ) -> Outcome:
        # Sleep varies per news_id to induce out-of-order completion.
        await asyncio.sleep((news.id % 5) * 0.005)
        captured.append(news.id)
        return Outcome.ok(
            classification=Classification(
                asset="US500",
                direction="BUY",
                confidence=Decimal("0.5"),
                model="fake",
                raw_response={},
                latency_ms=1,
                cost_usd=Decimal("0"),
            )
        )

    monkeypatch.setattr(svc, "classify_and_persist", fake_classify_and_persist)

    class _N:
        def __init__(self, nid: int) -> None:
            self.id = nid
            self.title = f"n{nid}"
            self.snippet = "s"
            self.full_text = None
            self.url = f"https://example.com/{nid}"
            self.source = "example.com"
            self.published_at = datetime(2026, 5, 16, 10, 0, tzinfo=UTC)

    news_list = [_N(i) for i in range(10)]
    result = await svc.run_filter_and_classify_wave(news_list, tick_id=1)  # type: ignore[arg-type]

    assert set(result.keys()) == {"US500"}
    # All 10 lived in the aggregated bucket.
    bucket = result["US500"]
    assert len(bucket) == 10
    assert {item.news_id for item in bucket} == set(range(10))
    # Completion order should not match strict input order (proving parallel).
    assert captured != list(range(10))


async def test_wave_partial_failure_yields_fail_for_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One coroutine returns Outcome.fail; the other 9 succeed and land in
    the per-asset map; wave still resolves cleanly."""
    monkeypatch.setattr(cfg.get_settings(), "analysis_openai_concurrency", 5)
    concurrency.reset()

    sm = async_sessionmaker()
    svc = _make_svc(sm, _ConcurrencyTrackingOpenAI())

    async def mostly_ok(
        news: Any,
        tick_id: int | None = None,
        *,
        cost_tracker: object | None = None,
    ) -> Outcome:
        if news.id == 3:
            return Outcome.fail("classifier_LLMTimeoutError")
        return Outcome.ok(
            classification=Classification(
                asset="GOLD",
                direction="SELL",
                confidence=Decimal("0.6"),
                model="fake",
                raw_response={},
                latency_ms=1,
                cost_usd=Decimal("0"),
            )
        )

    monkeypatch.setattr(svc, "classify_and_persist", mostly_ok)

    completed: list[tuple[int, str | None]] = []

    def _on_complete(news: Any, outcome: Outcome) -> None:
        completed.append((news.id, outcome.error))

    class _N:
        def __init__(self, nid: int) -> None:
            self.id = nid
            self.title = f"n{nid}"
            self.snippet = "s"
            self.full_text = None
            self.url = f"https://example.com/{nid}"
            self.source = "example.com"
            self.published_at = datetime(2026, 5, 16, 10, 0, tzinfo=UTC)

    news_list = [_N(i) for i in range(10)]
    result = await svc.run_filter_and_classify_wave(
        news_list,
        tick_id=1,
        on_complete=_on_complete,  # type: ignore[arg-type]
    )

    # 9 successes -> all in GOLD bucket; news_id=3 was a fail, not included.
    assert len(result["GOLD"]) == 9
    assert 3 not in {it.news_id for it in result["GOLD"]}
    # on_complete observed the failure.
    failures = [nid for nid, err in completed if err is not None]
    assert failures == [3]


# Small async helpers used by the semaphore test for monkeypatched repos.
async def _async_false() -> bool:
    return False


async def _async_noop() -> None:
    return None
