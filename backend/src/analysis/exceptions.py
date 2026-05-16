"""Typed LLM-tier exceptions surfaced to the service layer.

Adapters may raise these to distinguish *recoverable failure modes* (timeout,
malformed response) from generic transport errors. The service-layer error
matrix (see `services.AnalysisServiceImpl`) maps them to `Outcome.fail(...)`
with a structured reason rather than propagating.
"""

from __future__ import annotations

from decimal import Decimal


class LLMTimeoutError(Exception):
    """The LLM call did not respond within the per-call timeout."""


class LLMValidationError(Exception):
    """The LLM responded but the payload could not be parsed/validated
    (missing field, wrong type, JSON decode error)."""


class LLMBudgetExceededError(Exception):
    """Daily LLM cost cap (ADR-0015) has been exhausted.

    Infra-class, NOT LLM-class: the analysis service error matrix
    deliberately does NOT catch this. It propagates out of the coroutine so
    `asyncio.gather` cancels the remaining wave, the orchestrator catches
    it for tick teardown + alerting, and the rest of the tick fails partially
    with already-committed rows intact (slice 4 of
    analysis-async-parallelization).
    """

    def __init__(self, *, spent_usd: Decimal, budget_usd: Decimal) -> None:
        super().__init__(
            f"LLM daily budget exceeded: spent={spent_usd} USD"
            f" budget={budget_usd} USD"
        )
        self.spent_usd = spent_usd
        self.budget_usd = budget_usd
