"""Unit: orchestrator.progress live feed — current item + finished-item ring buffer."""

from __future__ import annotations

from src.orchestrator import progress
from src.orchestrator.progress import _FEED_MAX


def test_start_resets_feed_and_current() -> None:
    progress.start()
    progress.set_current(1, "title", "snippet")
    progress.finish_item("BUY 0.80")

    progress.start()

    snap = progress.snapshot()
    assert snap["current"] is None
    assert snap["feed"] == []


def test_set_current_exposes_in_progress_item_with_no_result() -> None:
    progress.start()
    progress.set_current(42, "Oil rallies", "Crude jumped 3% on supply fears")

    current = progress.snapshot()["current"]
    # Drill-down fields default to None until `finish_item` stamps them.
    assert current["news_id"] == 42
    assert current["title"] == "Oil rallies"
    assert current["snippet"] == "Crude jumped 3% on supply fears"
    assert current["result"] is None
    assert current["asset"] is None
    assert current["filter_decision"] is None
    assert current["classifier_direction"] is None


def test_finish_item_moves_current_into_feed_with_result() -> None:
    progress.start()
    progress.set_current(7, "Gold dips", "Spot gold fell on a stronger dollar")
    progress.finish_item(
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


def test_feed_is_newest_first() -> None:
    progress.start()
    for news_id in (1, 2, 3):
        progress.set_current(news_id, f"title {news_id}", "snippet")
        progress.finish_item("irrelevant")

    feed = progress.snapshot()["feed"]
    assert [item["news_id"] for item in feed] == [3, 2, 1]


def test_long_snippet_is_truncated() -> None:
    progress.start()
    progress.set_current(1, "title", "x" * 1000)

    snippet = progress.snapshot()["current"]["snippet"]
    assert len(snippet) <= progress._SNIPPET_MAX


def test_feed_is_bounded_ring_buffer() -> None:
    progress.start()
    for news_id in range(_FEED_MAX + 50):
        progress.set_current(news_id, "title", "snippet")
        progress.finish_item("irrelevant")

    feed = progress.snapshot()["feed"]
    assert len(feed) == _FEED_MAX
    # Newest retained, oldest evicted.
    assert feed[0]["news_id"] == _FEED_MAX + 49
    assert feed[-1]["news_id"] == 50
