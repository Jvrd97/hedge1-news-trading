"""Unit: orchestrator.progress live consilium stream — bounded turn/verdict
buffers fed by the moderator observer hooks (consilium-07).

The stream is an in-memory UI affordance only (ADR-0016); the durable record
stays the final `_persist_synthesis` transaction. These tests pin the bounded
ring-buffer behaviour, content trimming, and reset-on-start.
"""

from __future__ import annotations

from src.orchestrator import progress
from src.orchestrator.progress import (
    _CONSILIUM_CONTENT_MAX,
    _CONSILIUM_TURNS_MAX,
)


def test_start_resets_consilium_stream() -> None:
    progress.start()
    progress.consilium_turn_recorded(
        "GOLD", turn_idx=0, agent="GPT", role="coordinator", content="hi", model="m"
    )
    progress.consilium_verdict_recorded(
        "GOLD", agent="GPT", direction="BUY", confidence=0.8, has_veto=False
    )

    progress.start()

    snap = progress.snapshot()
    assert snap["consilium_turns"] == []
    assert snap["consilium_verdicts"] == []


def test_turn_recorded_appends_in_order_with_asset() -> None:
    progress.start()
    progress.consilium_turn_recorded(
        "GOLD", turn_idx=0, agent="GPT", role="coordinator", content="a", model="m1"
    )
    progress.consilium_turn_recorded(
        "NVDA", turn_idx=1, agent="DEEPSEEK", role="analyst", content="b", model="m2"
    )

    turns = progress.snapshot()["consilium_turns"]
    assert [t["asset"] for t in turns] == ["GOLD", "NVDA"]
    assert [t["agent"] for t in turns] == ["GPT", "DEEPSEEK"]
    assert turns[0]["role"] == "coordinator"
    assert turns[1]["model"] == "m2"


def test_turn_content_is_trimmed() -> None:
    progress.start()
    long = "x" * (_CONSILIUM_CONTENT_MAX + 50)
    progress.consilium_turn_recorded(
        "GOLD", turn_idx=0, agent="GPT", role="coordinator", content=long, model="m"
    )

    turns = progress.snapshot()["consilium_turns"]
    assert len(turns[0]["content"]) == _CONSILIUM_CONTENT_MAX


def test_turn_buffer_is_bounded_newest_kept() -> None:
    progress.start()
    overflow = _CONSILIUM_TURNS_MAX + 20
    for i in range(overflow):
        progress.consilium_turn_recorded(
            "GOLD", turn_idx=i, agent="GPT", role="coordinator", content="c", model="m"
        )

    turns = progress.snapshot()["consilium_turns"]
    assert len(turns) == _CONSILIUM_TURNS_MAX
    # Oldest evicted, newest retained.
    assert turns[0]["turn_idx"] == overflow - _CONSILIUM_TURNS_MAX
    assert turns[-1]["turn_idx"] == overflow - 1


def test_verdict_recorded_appends() -> None:
    progress.start()
    progress.consilium_verdict_recorded(
        "GOLD", agent="GEMINI", direction=None, confidence=None, has_veto=True
    )

    verdicts = progress.snapshot()["consilium_verdicts"]
    assert len(verdicts) == 1
    assert verdicts[0]["asset"] == "GOLD"
    assert verdicts[0]["agent"] == "GEMINI"
    assert verdicts[0]["direction"] is None
    assert verdicts[0]["has_veto"] is True
