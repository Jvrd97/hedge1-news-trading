# [review:need-review] chat-memory
# summary: unit tests for chat.services — prompt assembly (memory, snapshot,
# last N messages), reply flow on a fake model, fact extraction and dedupe.
"""Unit: the chat service against an in-memory store and a fake model.

What these lock down:
  * the system prompt carries every memory fact and the live snapshot
  * only the last `HISTORY_MESSAGES` messages reach the model, oldest first
  * a model that does not answer raises `ChatUnavailableError`, and the
    operator's message is stored anyway
  * fact extraction parses a JSON list, tolerates prose around it and garbage,
    caps the count, and never stores a fact twice
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

import pytest
from src.chat.repo import StoredFact, StoredMessage
from src.chat.services import (
    HISTORY_MESSAGES,
    MAX_FACTS_PER_TURN,
    ChatUnavailableError,
    build_messages,
    normalize_fact,
    parse_facts,
    remember,
    reply,
)

MODEL = "test-model"
NOW = datetime(2026, 10, 9, tzinfo=UTC)


@dataclass
class _Reply:
    content: str


@dataclass
class FakeStore:
    messages: list[StoredMessage] = field(default_factory=list)
    facts: list[StoredFact] = field(default_factory=list)
    keys: set[str] = field(default_factory=set)

    async def add_message(self, role: str, content: str) -> StoredMessage:
        msg = StoredMessage(id=len(self.messages) + 1, role=role, content=content, created_at=NOW)
        self.messages.append(msg)
        return msg

    async def recent_messages(self, limit: int) -> list[StoredMessage]:
        return self.messages[-limit:]

    async def list_facts(self) -> list[StoredFact]:
        return list(self.facts)

    async def add_fact(
        self, content: str, *, content_key: str, source_message_id: int | None
    ) -> StoredFact | None:
        if content_key in self.keys:
            return None
        self.keys.add(content_key)
        fact = StoredFact(
            id=len(self.facts) + 1,
            content=content,
            source_message_id=source_message_id,
            created_at=NOW,
        )
        self.facts.append(fact)
        return fact


class FakeModel:
    def __init__(self, *answers: str | None) -> None:
        self._answers = list(answers)
        self.calls: list[list[dict[str, str]]] = []

    async def __call__(self, messages: list[dict[str, str]], *, model: str) -> _Reply | None:
        assert model == MODEL
        self.calls.append(messages)
        answer = self._answers.pop(0)
        return None if answer is None else _Reply(answer)


def _fact(fact_id: int, content: str) -> StoredFact:
    return StoredFact(id=fact_id, content=content, source_message_id=None, created_at=NOW)


def _msg(msg_id: int, role: str, content: str) -> StoredMessage:
    return StoredMessage(id=msg_id, role=role, content=content, created_at=NOW)


def test_system_prompt_carries_memory_and_snapshot() -> None:
    messages = build_messages(
        facts=[_fact(1, "Оператор торгует только GOLD"), _fact(2, "Отвечать коротко")],
        history=[_msg(1, "user", "привет")],
        snapshot="Open positions: none",
    )
    system = messages[0]
    assert system["role"] == "system"
    assert "Оператор торгует только GOLD" in system["content"]
    assert "Отвечать коротко" in system["content"]
    assert "Open positions: none" in system["content"]
    assert messages[1:] == [{"role": "user", "content": "привет"}]


async def test_reply_sends_only_last_n_messages_oldest_first() -> None:
    store = FakeStore()
    for i in range(HISTORY_MESSAGES + 5):
        await store.add_message("user" if i % 2 == 0 else "assistant", f"m{i}")
    model = FakeModel("ответ")

    turn = await reply(store, "последний", complete=model, model=MODEL, snapshot="")

    sent = model.calls[0]
    history = sent[1:]
    assert len(history) == HISTORY_MESSAGES
    assert history[-1] == {"role": "user", "content": "последний"}
    assert [m["content"] for m in history][:2] == ["m6", "m7"]
    assert turn.assistant.content == "ответ"
    assert store.messages[-1].role == "assistant"


async def test_reply_without_answer_raises_and_keeps_user_message() -> None:
    store = FakeStore()
    with pytest.raises(ChatUnavailableError):
        await reply(store, "есть кто?", complete=FakeModel(None), model=MODEL, snapshot="")
    assert [(m.role, m.content) for m in store.messages] == [("user", "есть кто?")]


async def test_reply_blank_answer_is_unavailable() -> None:
    store = FakeStore()
    with pytest.raises(ChatUnavailableError):
        await reply(store, "?", complete=FakeModel("   "), model=MODEL, snapshot="")


async def test_reply_provider_error_is_unavailable() -> None:
    async def broken(messages: list[dict[str, str]], *, model: str) -> _Reply | None:
        raise RuntimeError("key missing")

    store = FakeStore()
    with pytest.raises(ChatUnavailableError, match="key missing"):
        await reply(store, "?", complete=broken, model=MODEL, snapshot="")
    assert len(store.messages) == 1


def test_parse_facts_plain_list() -> None:
    assert parse_facts('["a", "b"]') == ["a", "b"]


def test_parse_facts_inside_prose_and_fence() -> None:
    raw = 'Here you go:\n```json\n["Риск 1% на сделку"]\n```'
    assert parse_facts(raw) == ["Риск 1% на сделку"]


def test_parse_facts_object_form() -> None:
    assert parse_facts('{"facts": ["x"]}') == ["x"]


@pytest.mark.parametrize("raw", ["", "nothing", "[", '{"a": 1}', "[1, null, {}]", "[]"])
def test_parse_facts_garbage_is_empty(raw: str) -> None:
    assert parse_facts(raw) == []


def test_parse_facts_caps_count() -> None:
    raw = '["a", "b", "c", "d", "e"]'
    assert len(parse_facts(raw)) == MAX_FACTS_PER_TURN


def test_normalize_fact_ignores_case_space_and_trailing_dot() -> None:
    assert normalize_fact("  Риск  1%  на сделку. ") == normalize_fact("риск 1% на сделку")


async def test_remember_stores_new_facts_and_dedupes() -> None:
    store = FakeStore()
    await store.add_fact(
        "Риск 1% на сделку", content_key=normalize_fact("Риск 1% на сделку"), source_message_id=None
    )
    model = FakeModel(
        '["риск 1% на сделку.", "Без торговли по пятницам", "без торговли  по пятницам"]'
    )

    stored = await remember(
        store,
        complete=model,
        model=MODEL,
        user_content="не торгуй по пятницам",
        assistant=_msg(2, "assistant", "ок"),
    )

    assert [f.content for f in stored] == ["Без торговли по пятницам"]
    assert stored[0].source_message_id == 2
    assert len(store.facts) == 2
    prompt = model.calls[0][-1]["content"]
    assert "Риск 1% на сделку" in prompt


async def test_remember_tolerates_failure() -> None:
    async def broken(messages: list[dict[str, str]], *, model: str) -> _Reply | None:
        raise RuntimeError("down")

    store = FakeStore()
    assert (
        await remember(
            store,
            complete=broken,
            model=MODEL,
            user_content="x",
            assistant=_msg(2, "assistant", "y"),
        )
        == []
    )
    assert (
        await remember(
            store,
            complete=FakeModel("not json at all"),
            model=MODEL,
            user_content="x",
            assistant=_msg(2, "assistant", "y"),
        )
        == []
    )
    assert store.facts == []
