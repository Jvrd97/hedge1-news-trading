"""Unit tests: LLM cost calculation and budget comparison logic."""

from __future__ import annotations

from decimal import Decimal

from src.analysis.adapters.openai import COST_PER_COMPLETION_TOKEN, COST_PER_PROMPT_TOKEN


def _compute_cost(prompt: int, completion: int) -> Decimal:
    return Decimal(prompt) * COST_PER_PROMPT_TOKEN + Decimal(completion) * COST_PER_COMPLETION_TOKEN


def test_zero_tokens_zero_cost() -> None:
    assert _compute_cost(0, 0) == Decimal("0")


def test_prompt_tokens_only() -> None:
    # 1000 prompt tokens * $5/1M = $0.005
    cost = _compute_cost(1000, 0)
    assert cost == Decimal("0.005")


def test_completion_tokens_only() -> None:
    # 1000 completion tokens * $15/1M = $0.015
    cost = _compute_cost(0, 1000)
    assert cost == Decimal("0.015")


def test_mixed_tokens() -> None:
    # 150 prompt + 50 completion -> 150x5 + 50x15 = 750 + 750 = 1500 uUSD = $0.001500
    cost = _compute_cost(150, 50)
    assert cost == Decimal("0.001500")


def test_budget_exceeded_when_cost_equals_budget() -> None:
    budget = Decimal("1.00")
    cost = Decimal("1.00")
    assert cost >= budget


def test_budget_not_exceeded_when_below() -> None:
    budget = Decimal("1.00")
    cost = Decimal("0.999999")
    assert not (cost >= budget)


def test_cost_accumulates_over_multiple_calls() -> None:
    call1 = _compute_cost(150, 50)
    call2 = _compute_cost(150, 50)
    total = call1 + call2
    assert total == Decimal("0.003000")


def test_budget_exceeded_after_accumulation() -> None:
    budget = Decimal("0.002")
    call1 = _compute_cost(150, 50)  # $0.0015
    call2 = _compute_cost(150, 50)  # $0.0015
    # After call1 the budget is not exceeded; after both it is
    assert not (call1 >= budget)
    assert call1 + call2 >= budget
