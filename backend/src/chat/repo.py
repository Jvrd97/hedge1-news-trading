# [review:need-review] chat-memory
# summary: persistence for the chat — messages in one thread, memory facts
# deduplicated by their normalised key; SqlChatStore adapts it to the service.
"""Persistence for the operator chat.

Every function returns a frozen record, never an ORM row, so nothing lazy can
reach the API layer after the session is gone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.chat.models import ChatMemoryFact, ChatMessage

# Page size ceiling for the history endpoint.
MAX_MESSAGES_LIMIT = 500


@dataclass(frozen=True, slots=True)
class StoredMessage:
    """One `chat_messages` row, detached from the session."""

    id: int
    role: str
    content: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredFact:
    """One `chat_memory` row, detached from the session."""

    id: int
    content: str
    source_message_id: int | None
    created_at: datetime


async def insert_message(session: AsyncSession, *, role: str, content: str) -> StoredMessage:
    """Append one message to the thread and commit."""
    row = ChatMessage(role=role, content=content)
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return _message(row)


async def list_recent_messages(session: AsyncSession, limit: int) -> list[StoredMessage]:
    """The last `limit` messages, oldest first — the order a prompt reads them in."""
    rows = (
        await session.execute(
            select(ChatMessage)
            .order_by(ChatMessage.id.desc())
            .limit(min(limit, MAX_MESSAGES_LIMIT))
        )
    ).scalars()
    return [_message(row) for row in reversed(list(rows))]


async def clear_messages(session: AsyncSession) -> int:
    """Delete the whole thread; memory facts stay. Returns how many went."""
    count = (await session.execute(select(func.count()).select_from(ChatMessage))).scalar_one()
    await session.execute(delete(ChatMessage))
    await session.commit()
    return int(count)


async def list_facts(session: AsyncSession) -> list[StoredFact]:
    """Every memory fact, oldest first."""
    rows = (await session.execute(select(ChatMemoryFact).order_by(ChatMemoryFact.id))).scalars()
    return [_fact(row) for row in rows]


async def insert_fact(
    session: AsyncSession,
    *,
    content: str,
    content_key: str,
    source_message_id: int | None,
) -> StoredFact | None:
    """Store one fact, or return None when its key is already stored."""
    stmt = (
        insert(ChatMemoryFact)
        .values(content=content, content_key=content_key, source_message_id=source_message_id)
        .on_conflict_do_nothing(constraint="uq_chat_memory_content_key")
        .returning(ChatMemoryFact)
    )
    row = (await session.execute(stmt)).scalar_one_or_none()
    stored = None if row is None else _fact(row)
    await session.commit()
    return stored


async def delete_fact(session: AsyncSession, fact_id: int) -> bool:
    """Delete one fact; False when no such id exists."""
    result = await session.execute(
        delete(ChatMemoryFact).where(ChatMemoryFact.id == fact_id).returning(ChatMemoryFact.id)
    )
    deleted = result.scalar_one_or_none() is not None
    await session.commit()
    return deleted


class SqlChatStore:
    """The service's `ChatStore`, backed by one session."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add_message(self, role: str, content: str) -> StoredMessage:
        return await insert_message(self._session, role=role, content=content)

    # Reads end their transaction: the service calls the model right after
    # them, and a session left "idle in transaction" for minutes of CLI time
    # pins a pool connection and blocks vacuum.
    async def recent_messages(self, limit: int) -> list[StoredMessage]:
        rows = await list_recent_messages(self._session, limit)
        await self._session.commit()
        return rows

    async def list_facts(self) -> list[StoredFact]:
        facts = await list_facts(self._session)
        await self._session.commit()
        return facts

    async def add_fact(
        self, content: str, *, content_key: str, source_message_id: int | None
    ) -> StoredFact | None:
        return await insert_fact(
            self._session,
            content=content,
            content_key=content_key,
            source_message_id=source_message_id,
        )


def _message(row: ChatMessage) -> StoredMessage:
    return StoredMessage(id=row.id, role=row.role, content=row.content, created_at=row.created_at)


def _fact(row: ChatMemoryFact) -> StoredFact:
    return StoredFact(
        id=row.id,
        content=row.content,
        source_message_id=row.source_message_id,
        created_at=row.created_at,
    )
