"""Unit: orchestrator.progress live feed — wave-1 counters + finished-item
ring buffer.

Slice 2 of analysis-async-parallelization replaced the per-item
`set_current`/`finish_item` protocol with `wave1_start_item` +
`wave1_record_item`. These tests pin the new shape.
"""

from __future__ import annotations

from src.orchestrator import progress
from src.orchestrator.progress import _FEED_MAX


def test_start_resets_feed_and_wave1_counters() -> None:
    progress.start()
    progress.wave1_start_item()
    progress.wave1_record_item(1, "title", "snippet", "BUY 0.80")

    progress.start()

    snap = progress.snapshot()
    assert snap["current"] is None
    assert snap["feed"] == []
    assert snap["wave1"] == {
        "started": 0,
        "completed": 0,
        "failed": 0,
        "in_flight": 0,
    }


def test_wave1_start_increments_started_and_in_flight() -> None:
    progress.start()
    progress.wave1_start_item()
    progress.wave1_start_item()

    snap = progress.snapshot()
    assert snap["wave1"]["started"] == 2
    assert snap["wave1"]["in_flight"] == 2


def test_wave1_record_item_appends_to_feed_with_drill_down() -> None:
    progress.start()
    progress.wave1_start_item()
    progress.wave1_record_item(
        7,
        "Gold dips",
        "Spot gold fell on a stronger dollar",
        "SELL 0.61",
        asset="GOLD",
        filter_decision="relevant",
        filter_model="qwen2.5:3b-instruct",
        filter_confidence=0.82,
        classifier_direction="SELL",
        classifier_confidence=0.61,
    )

    snap = progress.snapshot()
    assert snap["current"] is None
    assert len(snap["feed"]) == 1
    entry = snap["feed"][0]
    assert entry["news_id"] == 7
    assert entry["title"] == "Gold dips"
    assert entry["result"] == "SELL 0.61"
    assert entry["asset"] == "GOLD"
    assert entry["filter_decision"] == "relevant"
    assert entry["filter_model"] == "qwen2.5:3b-instruct"
    assert entry["filter_confidence"] == 0.82
    assert entry["classifier_direction"] == "SELL"
    assert entry["classifier_confidence"] == 0.61
    assert snap["wave1"]["completed"] == 1
    assert snap["wave1"]["failed"] == 0
    assert snap["wave1"]["in_flight"] == 0


def test_wave1_record_item_failed_bumps_failed_counter() -> None:
    progress.start()
    progress.wave1_start_item()
    progress.wave1_record_item(
        9, "X", "Y", "error", failed=True
    )

    snap = progress.snapshot()
    assert snap["wave1"]["completed"] == 0
    assert snap["wave1"]["failed"] == 1


def test_feed_is_newest_first() -> None:
    progress.start()
    for news_id in (1, 2, 3):
        progress.wave1_start_item()
        progress.wave1_record_item(news_id, f"title {news_id}", "snippet", "irrelevant")

    feed = progress.snapshot()["feed"]
    assert [item["news_id"] for item in feed] == [3, 2, 1]


def test_long_snippet_is_truncated() -> None:
    progress.start()
    progress.wave1_start_item()
    progress.wave1_record_item(1, "title", "x" * 1000, "irrelevant")

    snippet = progress.snapshot()["feed"][0]["snippet"]
    assert len(snippet) <= progress._SNIPPET_MAX


def test_feed_is_bounded_ring_buffer() -> None:
    progress.start()
    for news_id in range(_FEED_MAX + 50):
        progress.wave1_start_item()
        progress.wave1_record_item(news_id, "title", "snippet", "irrelevant")

    feed = progress.snapshot()["feed"]
    assert len(feed) == _FEED_MAX
    # Newest retained, oldest evicted.
    assert feed[0]["news_id"] == _FEED_MAX + 49
    assert feed[-1]["news_id"] == 50


def test_none_verdict_is_recorded_without_counting_as_a_signal() -> None:
    """A consilium that stands aside must still show up in the synth footer.

    Dropping NONE verdicts left the UI claiming the synth phase produced
    nothing after minutes of deliberation.
    """
    progress.start()
    progress.record_synth_signal("BTTUSD", None, None, rationale="no edge")
    progress.record_synth_signal("TSLA", "BUY", 0.8, signal_id=7)

    snap = progress.snapshot()
    entries = {s["asset"]: s for s in snap["synth_signals"]}

    assert entries["BTTUSD"]["direction"] is None
    assert entries["BTTUSD"]["status"] == "no_trade"
    assert entries["TSLA"]["status"] == "pending"
    # Only the tradeable verdict counts toward the header's signal tally.
    assert snap["signals_created"] == 1
