# [review:need-review] chat-memory
# summary: Pydantic DTOs for /api/chat — messages, memory facts, request bodies.
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.chat.repo import StoredFact, StoredMessage
from src.chat.services import MAX_FACT_CHARS

# One operator message. Long enough for a pasted log or article.
MAX_USER_MESSAGE_CHARS = 20_000


class ChatMessageDTO(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime

    @classmethod
    def from_stored(cls, msg: StoredMessage) -> ChatMessageDTO:
        role: Literal["user", "assistant"] = "user" if msg.role == "user" else "assistant"
        return cls(id=msg.id, role=role, content=msg.content, created_at=msg.created_at)


class MemoryFactDTO(BaseModel):
    id: int
    content: str
    source_message_id: int | None
    created_at: datetime

    @classmethod
    def from_stored(cls, fact: StoredFact) -> MemoryFactDTO:
        return cls(
            id=fact.id,
            content=fact.content,
            source_message_id=fact.source_message_id,
            created_at=fact.created_at,
        )


class SendMessageDTO(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_USER_MESSAGE_CHARS)


class AddFactDTO(BaseModel):
    content: str = Field(min_length=1, max_length=MAX_FACT_CHARS)


class DeletedDTO(BaseModel):
    deleted: int
