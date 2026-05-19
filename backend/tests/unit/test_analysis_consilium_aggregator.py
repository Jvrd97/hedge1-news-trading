"""Unit: consilium.aggregator — deterministic majority + critic-veto rule.

Table-driven over the verdict combinations the PRD enumerates:
  * unanimous BUY (3/3)
  * majority BUY (2/3) without veto
  * majority BUY (2/3) overridden by a Gemini NONE veto at confidence >= threshold
  * a sub-threshold Gemini NONE does NOT veto
  * scatter (all three different) -> NONE
  * degraded 2-agent unanimous (2/2) -> trade
  * degraded 2-agent split (1/1) -> NONE
"""

from __future__ import annotations

from decimal import Decimal

from src.analysis.consilium import DEEPSEEK_AGENT, GEMINI_AGENT, GPT_AGENT, Verdict
from src.analysis.consilium.aggregator import AggregatedDecision, aggregate

_THRESHOLD = 0.8


def _v(agent: str, direction: str | None, confidence: float) -> Verdict:
    return Verdict(
        agent=agent,
        direction=direction,
        confidence=Decimal(str(confidence)),
        rationale="r",
        has_veto=False,
    )


def _aggregate(verdicts: list[Verdict]) -> AggregatedDecision:
    return aggregate(
        verdicts, critic_agent=GEMINI_AGENT, veto_threshold=_THRESHOLD
    )


def test_unanimous_buy() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.9),
            _v(DEEPSEEK_AGENT, "BUY", 0.7),
            _v(GEMINI_AGENT, "BUY", 0.8),
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    # mean of all three agreeing confidences
    assert result.confidence == Decimal("0.8")
    assert set(result.majority_agents) == {GPT_AGENT, DEEPSEEK_AGENT, GEMINI_AGENT}


def test_majority_buy_without_veto() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.8),
            _v(DEEPSEEK_AGENT, "BUY", 0.6),
            _v(GEMINI_AGENT, "SELL", 0.5),
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    # mean of the two agreeing (GPT + DeepSeek)
    assert result.confidence == Decimal("0.7")
    assert set(result.majority_agents) == {GPT_AGENT, DEEPSEEK_AGENT}


def test_gemini_veto_overrides_majority() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.9),
            _v(DEEPSEEK_AGENT, "BUY", 0.85),
            _v(GEMINI_AGENT, None, 0.9),  # NONE at >= threshold
        ]
    )
    assert result.direction is None
    assert result.has_veto is True
    assert result.majority_agents == []


def test_gemini_none_below_threshold_does_not_veto() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.9),
            _v(DEEPSEEK_AGENT, "BUY", 0.85),
            _v(GEMINI_AGENT, None, 0.5),  # NONE but below threshold
        ]
    )
    assert result.direction == "BUY"
    assert result.has_veto is False
    assert set(result.majority_agents) == {GPT_AGENT, DEEPSEEK_AGENT}


def test_scatter_returns_none() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.6),
            _v(DEEPSEEK_AGENT, "SELL", 0.6),
            _v(GEMINI_AGENT, None, 0.4),
        ]
    )
    assert result.direction is None
    assert result.has_veto is False
    assert result.majority_agents == []


def test_degraded_two_agent_unanimous() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "SELL", 0.7),
            _v(DEEPSEEK_AGENT, "SELL", 0.9),
        ]
    )
    assert result.direction == "SELL"
    assert result.has_veto is False
    assert result.confidence == Decimal("0.8")
    assert set(result.majority_agents) == {GPT_AGENT, DEEPSEEK_AGENT}


def test_degraded_two_agent_split_returns_none() -> None:
    result = _aggregate(
        [
            _v(GPT_AGENT, "BUY", 0.7),
            _v(DEEPSEEK_AGENT, "SELL", 0.7),
        ]
    )
    assert result.direction is None
    assert result.majority_agents == []


def test_empty_verdicts_returns_none() -> None:
    result = _aggregate([])
    assert result.direction is None
    assert result.has_veto is False
