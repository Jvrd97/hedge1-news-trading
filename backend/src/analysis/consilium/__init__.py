"""Consilium scaffold (consilium-02).

Multi-agent synthesis loop. Slice 02 ships a degenerate single-agent variant
(GPT only) so the surrounding plumbing — turn persistence, verdict capture,
hard cap, transcript surfacing — can land before Anthropic/Gemini analysts
(slices 03/04) join.
"""

from __future__ import annotations

from src.analysis.consilium.aggregator import AggregatedDecision, aggregate
from src.analysis.consilium.moderator import (
    ANALYST_AGENT,
    CONSILIUM_ROUNDS,
    COORDINATOR_AGENT,
    CRITIC_AGENT,
    HARD_CAP_TURNS,
    MAX_TURNS_PER_AGENT,
    MIN_TURNS_PER_AGENT,
    OPTIMIST_AGENT,
    Moderator,
)
from src.analysis.consilium.schemas import ConsiliumResult, Turn, Verdict

__all__ = [
    "ANALYST_AGENT",
    "CONSILIUM_ROUNDS",
    "COORDINATOR_AGENT",
    "CRITIC_AGENT",
    "HARD_CAP_TURNS",
    "MAX_TURNS_PER_AGENT",
    "MIN_TURNS_PER_AGENT",
    "OPTIMIST_AGENT",
    "AggregatedDecision",
    "ConsiliumResult",
    "Moderator",
    "Turn",
    "Verdict",
    "aggregate",
]
