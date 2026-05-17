"""Unit tests for analysis slice 4: CostTracker atomicity + kill-switch.

Pins three invariants of the ADR-0015 daily LLM cost cap:

  - `check_and_reserve` raises `LLMBudgetExceededError` once `spent >= budget`.
  - `record` is atomic under concurrent calls — N coroutines each adding
    `cost` produces exactly `N * cost` in the spent total (no lost updates).
  - The Qwen filter path skips `check_and_reserve` (local inference, no $
    cost) but still produces a `cost_usd=0` audit row via `record_llm_call`.

These are pure unit tests — no DB, no httpx. The DB is exercised only at
the orchestrator boundary in the integration tests.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from src.analysis import concurrency
from src.analysis.cost_tracker import CostTracker
from src.analysis.exceptions import LLMBudgetExceededError
from src.analysis.services import AnalysisServiceImpl
from src.shared import config as cfg

pytestmark = pytest.mark.asyncio


# ── CostTracker invariants ────────────────────────────────────────────────


async def test_check_and_reserve_raises_at_threshold() -> None:
    """Spent exactly at budget triggers the kill switch."""
    tracker = CostTracker(
        budget_usd=Decimal("1.00"), spent_today=Decimal("1.00")
    )
    with pytest.raises(LLMBudgetExceededError) as exc_info:
        await tracker.check_and_reserve()
    assert exc_info.value.spent_usd == Decimal("1.00")
    assert exc_info.value.budget_usd == Decimal("1.00")


async def test_check_and_reserve_passes_below_threshold() -> None:
    """Just below the budget the tracker stays quiet."""
    tracker = CostTracker(
        budget_usd=Decimal("1.00"), spent_today=Decimal("0.99")
    )
    await tracker.check_and_reserve()  # no raise


async def test_record_increments_spent() -> None:
    tracker = CostTracker(
        budget_usd=Decimal("10.00"), spent_today=Decimal("0")
    )
    await tracker.record(Decimal("0.25"))
    await tracker.record(Decimal("0.50"))
    assert await tracker.spent_usd() == Decimal("0.75")


async def test_record_is_atomic_under_concurrent_calls() -> None:
    """N coroutines each calling `record(cost)` produce exactly `N*cost` —
    proves the asyncio.Lock prevents lost-update races (would also hold
    without a lock in single-threaded asyncio without internal awaits, but
    the lock is contractual)."""
    tracker = CostTracker(
        budget_usd=Decimal("1000"), spent_today=Decimal("0")
    )
    n = 100
    cost = Decimal("0.01")
    await asyncio.gather(*[tracker.record(cost) for _ in range(n)])
    assert await tracker.spent_usd() == cost * n


async def test_check_and_record_serialized_under_concurrency() -> None:
    """Under concurrent fan-out where the wave will fully exhaust the
    budget, *some* coroutines pass and *some* raise — but the total spend
    never exceeds budget by more than one call's worth (each check happens
    before its record under the same lock)."""
    budget = Decimal("0.10")
    tracker = CostTracker(budget_usd=budget, spent_today=Decimal("0"))
    per_call = Decimal("0.01")
    successes = 0
    failures = 0

    async def one() -> None:
        nonlocal successes, failures
        try:
            await tracker.check_and_reserve()
        except LLMBudgetExceededError:
            failures += 1
            return
        await tracker.record(per_call)
        successes += 1

    await asyncio.gather(*[one() for _ in range(50)])
    # Once spent reaches budget, all subsequent check_and_reserve calls raise.
    assert await tracker.spent_usd() == budget
    assert successes == int(budget / per_call)
    assert failures == 50 - successes


# ── Qwen path: no check_and_reserve, audits cost_usd=0 ────────────────────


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


def _make_svc(sm: Any) -> AnalysisServiceImpl:
    return AnalysisServiceImpl(
        sessionmaker=sm,
        http=httpx.AsyncClient(),
        ollama_url="http://localhost:11434",
        qwen_model="fake-qwen",
        qwen_threshold=0.5,
        daily_budget_usd=Decimal("10.0"),
        openai_api_key=None,
        classifier_assets=("US500",),
    )


@pytest.mark.skip(
    reason="Qwen primary filter path is temporarily disabled in services._run_filter "
    "(routes straight to gpt-4o-mini while Ollama endpoint is unresponsive). "
    "Re-enable this test when the qwen primary path is restored."
)
async def test_qwen_path_skips_check_and_reserve(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Qwen filter path never touches the cost tracker — even at a
    budget already exhausted, the filter still runs and audits `cost_usd=0`.
    """
    monkeypatch.setattr(cfg.get_settings(), "analysis_openai_concurrency", 3)
    concurrency.reset()

    qwen_recorded: list[Decimal] = []

    async def _fake_record_llm_call(
        session: Any,
        *,
        news_id: int,
        model: str,
        decision: str,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
        qwen_confidence: Decimal | None = None,
        raw_response: dict[str, object] | None = None,
        cost_usd: Decimal = Decimal("0"),
    ) -> None:
        qwen_recorded.append(cost_usd)

    monkeypatch.setattr(
        "src.analysis.services.repo.record_llm_call",
        _fake_record_llm_call,
    )

    sm = async_sessionmaker()
    svc = _make_svc(sm)
    svc._qwen = _PassQwen()  # type: ignore[assignment]

    # Even an exhausted tracker — the Qwen path must not raise. The fake
    # session is never awaited because we patched the repo helpers.
    exhausted = CostTracker(
        budget_usd=Decimal("0"), spent_today=Decimal("999")
    )

    class _Sess:
        async def commit(self) -> None:
            return None

    outcome, passed = await svc._run_filter(
        _Sess(),  # type: ignore[arg-type]
        news_id=1,
        title="t",
        snippet="s",
        text="x",
        cost_tracker=exhausted,
    )
    assert passed is True
    assert outcome.decision == "relevant"
    assert qwen_recorded == [Decimal("0")]
