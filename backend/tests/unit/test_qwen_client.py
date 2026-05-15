"""Unit: Qwen prompt shaping stays bounded before hitting Ollama."""

from __future__ import annotations

from src.analysis.adapters.qwen import _PROMPT_TEXT_LIMIT, _truncate_text_for_prompt


def test_truncate_text_for_prompt_keeps_short_text_unchanged() -> None:
    text = "macro headline"
    assert _truncate_text_for_prompt(text) == text


def test_truncate_text_for_prompt_clips_long_text_with_marker() -> None:
    text = "x" * (_PROMPT_TEXT_LIMIT + 25)

    truncated = _truncate_text_for_prompt(text)

    assert truncated.endswith("...(truncated)")
    assert len(truncated) == _PROMPT_TEXT_LIMIT + len("...(truncated)")
