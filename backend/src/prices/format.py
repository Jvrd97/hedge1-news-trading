# [review:need-review] run11-04
# summary: transport-neutral OHLC rendering shared by the consilium context and
# the legacy synthesizer prompt.
"""Prompt-facing rendering of price series.

Lives in `prices/` rather than in an adapter: the consilium moderator is
transport-independent and must not import `analysis.adapters.openai` to show a
candle chart.
"""

from __future__ import annotations

from src.prices.schemas import Candle


def format_ohlc(bars: list[Candle]) -> str:
    """Render bars as one line each — compact enough to inline in a prompt."""
    if not bars:
        return "(no bars)"
    return "\n".join(
        f"{bar.ts.isoformat()} O={bar.open} H={bar.high} L={bar.low} C={bar.close}"
        for bar in bars
    )
