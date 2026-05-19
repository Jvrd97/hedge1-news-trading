"""Consilium scaffold (consilium-02).

Multi-agent synthesis loop. Slice 02 ships a degenerate single-agent variant
(GPT only) so the surrounding plumbing — turn persistence, verdict capture,
hard cap, transcript surfacing — can land before Anthropic/Gemini analysts
(slices 03/04) join.
"""

from __future__ import annotations

from src.analysis.consilium.moderator import (
    CONSILIUM_ROUNDS,
    DEEPSEEK_AGENT,
    GPT_AGENT,
    HARD_CAP_TURNS,
    Moderator,
)
from src.analysis.consilium.schemas import ConsiliumResult, Turn, Verdict

__all__ = [
    "CONSILIUM_ROUNDS",
    "DEEPSEEK_AGENT",
    "GPT_AGENT",
    "HARD_CAP_TURNS",
    "ConsiliumResult",
    "Moderator",
    "Turn",
    "Verdict",
]
