# [review:need-review] integ-tests-misc
# summary: integration — /api/chat endpoints on Postgres with a stubbed model;
# the client sends the CSRF marker the guard requires on mutating requests.
"""Integration: the `/api/chat` endpoints.

Boundary: testcontainers Postgres behind an ASGITransport FastAPI client. The
model is stubbed at `src.chat.api.complete_text`, the one seam the router
reaches a provider through. ASGITransport runs background tasks before the
call returns, so memory extraction is visible to the next request.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from unittest.mock import patch

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from src.chat.schemas import MAX_USER_MESSAGE_CHARS
from src.shared.config import get_settings
from src.shared.csrf import CSRF_HEADER, CSRF_HEADER_VALUE
from src.shared.db.session import get_engine, get_sessionmaker
from src.web.main import create_app

REPLY = "Открытых позиций нет."
FACTS_JSON = '["Оператор предпочитает короткие ответы"]'


@dataclass
class _Reply:
    content: str


class _Model:
    """First call of a turn is the reply, the second the memory extraction."""

    def __init__(self, *answers: str | None) -> None:
        self.answers = list(answers)
        self.prompts: list[list[dict[str, str]]] = []

    async def __call__(self, messages: list[dict[str, str]], *, model: str) -> _Reply | None:
        self.prompts.append(messages)
        answer = self.answers.pop(0) if self.answers else None
        return None if answer is None else _Reply(answer)


@pytest_asyncio.fixture
async def chat_engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(database_url)
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE chat_memory, chat_messages RESTART IDENTITY"))
    yield engine
    await engine.dispose()


def _client() -> AsyncClient:
    get_settings.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    return AsyncClient(
        transport=ASGITransport(app=create_app()),
        base_url="http://test",
        headers={CSRF_HEADER: CSRF_HEADER_VALUE},
    )


async def test_send_returns_reply_and_extracts_memory(chat_engine: AsyncEngine) -> None:
    model = _Model(REPLY, FACTS_JSON)
    with patch("src.chat.api.complete_text", model):
        async with _client() as client:
            sent = await client.post("/api/chat/messages", json={"content": "Что открыто?"})
            history = await client.get("/api/chat/messages")
            memory = await client.get("/api/chat/memory")

    assert sent.status_code == 200
    assert sent.json()["role"] == "assistant"
    assert sent.json()["content"] == REPLY
    assert [(m["role"], m["content"]) for m in history.json()] == [
        ("user", "Что открыто?"),
        ("assistant", REPLY),
    ]
    assert [f["content"] for f in memory.json()] == ["Оператор предпочитает короткие ответы"]
    assert memory.json()[0]["source_message_id"] == sent.json()["id"]
    system = model.prompts[0][0]["content"]
    assert "Live system snapshot" in system


async def test_memory_reaches_the_next_prompt(chat_engine: AsyncEngine) -> None:
    model = _Model(REPLY, "[]")
    with patch("src.chat.api.complete_text", model):
        async with _client() as client:
            await client.post("/api/chat/memory", json={"content": "Риск 1% на сделку"})
            await client.post("/api/chat/messages", json={"content": "Привет"})

    assert "Риск 1% на сделку" in model.prompts[0][0]["content"]


async def test_no_answer_is_503_and_message_is_kept(chat_engine: AsyncEngine) -> None:
    with patch("src.chat.api.complete_text", _Model(None)):
        async with _client() as client:
            sent = await client.post("/api/chat/messages", json={"content": "Есть кто?"})
            history = await client.get("/api/chat/messages")

    assert sent.status_code == 503
    assert "saved" in sent.json()["detail"]
    assert [m["content"] for m in history.json()] == ["Есть кто?"]


async def test_memory_crud_and_clear_keeps_memory(chat_engine: AsyncEngine) -> None:
    with patch("src.chat.api.complete_text", _Model(REPLY, FACTS_JSON)):
        async with _client() as client:
            await client.post("/api/chat/messages", json={"content": "x"})
            added = await client.post(
                "/api/chat/memory", json={"content": "Без торговли по пятницам"}
            )
            duplicate = await client.post(
                "/api/chat/memory", json={"content": "без торговли  по пятницам."}
            )
            cleared = await client.delete("/api/chat/messages")
            history = await client.get("/api/chat/messages")
            memory = await client.get("/api/chat/memory")
            deleted = await client.delete(f"/api/chat/memory/{added.json()['id']}")
            missing = await client.delete(f"/api/chat/memory/{added.json()['id']}")
            after = await client.get("/api/chat/memory")

    assert added.status_code == 201
    assert duplicate.status_code == 409
    assert cleared.json() == {"deleted": 2}
    assert history.json() == []
    assert len(memory.json()) == 2
    assert all(f["source_message_id"] is None for f in memory.json())
    assert deleted.json() == {"deleted": 1}
    assert missing.status_code == 404
    assert [f["content"] for f in after.json()] == ["Оператор предпочитает короткие ответы"]


@pytest.mark.parametrize("content", ["", "x" * (MAX_USER_MESSAGE_CHARS + 1)])
async def test_send_validates_content(chat_engine: AsyncEngine, content: str) -> None:
    async with _client() as client:
        response = await client.post("/api/chat/messages", json={"content": content})
    assert response.status_code == 422
