"""CostTracker — enforces ADR-0015 daily LLM cost cap across a parallel tick.

Constructed once per tick by the orchestrator. Pre-loads `spent_today` from
`SUM(llm_calls.cost_usd) WHERE created_at >= today_utc`, then guards every
paid OpenAI call with a `check_and_reserve()` -> HTTP -> `record(cost)`
sequence inside the OpenAI semaphore. The internal `asyncio.Lock` serializes
the spent counter so concurrent coroutines cannot race past the budget — one
wave-wide kill switch.

Qwen calls are audited via `record_llm_call(..., cost_usd=0)` but skip
`check_and_reserve()` (local inference, no $ cost).

Slice 4 of analysis-async-parallelization. Not stored as instance state on
`AnalysisServiceImpl` — threaded through call sites so the service stays
stateless across ticks.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis import repo
from src.analysis.exceptions import LLMBudgetExceededError


class CostTracker:
    """Daily LLM cost cap with an async lock around the spent counter."""

    def __init__(self, *, budget_usd: Decimal, spent_today: Decimal) -> None:
        self._budget_usd = budget_usd
        self._spent_usd = spent_today
        self._lock = asyncio.Lock()

    @classmethod
    async def from_db(
        cls, session: AsyncSession, *, budget_usd: Decimal
    ) -> Self:
        """Build a tracker seeded with today's already-spent total.

        Uses `analysis.repo.today_cost_usd` (UTC midnight cutoff) so partial
        ticks earlier in the day count against the cap.
        """
        spent_today = await repo.today_cost_usd(session)
        return cls(budget_usd=budget_usd, spent_today=spent_today)

    @property
    def budget_usd(self) -> Decimal:
        return self._budget_usd

    async def spent_usd(self) -> Decimal:
        """Snapshot read of the running total, under the lock for consistency."""
        async with self._lock:
            return self._spent_usd

    async def check_and_reserve(self) -> None:
        """Raise `LLMBudgetExceededError` if `spent >= budget`.

        Called *before* every paid LLM HTTP request. The lock serializes the
        check against concurrent `record()` calls so two coroutines cannot
        slip past the cap simultaneously.
        """
        async with self._lock:
            if self._spent_usd >= self._budget_usd:
                raise LLMBudgetExceededError(
                    spent_usd=self._spent_usd,
                    budget_usd=self._budget_usd,
                )

    async def record(self, cost_usd: Decimal) -> None:
        """Increment the running spent total. Called *after* a successful
        paid LLM call settles, so failed calls don't burn budget."""
        async with self._lock:
            self._spent_usd += cost_usd
