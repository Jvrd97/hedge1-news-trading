# [review:need-review] chat-memory
# summary: chat_messages (the one conversation thread) and chat_memory (durable
# facts the assistant keeps across conversations).
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.shared.db.base import Base

ROLE_MAX_LENGTH = 16
ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"

# Dedupe key of a fact: its normalised text, cut to this width. Facts longer
# than this are already truncated by the service before they are stored.
FACT_KEY_MAX_LENGTH = 512


class ChatMessage(Base):
    """One turn of the operator chat. Order is `id`; there is one thread."""

    __tablename__ = "chat_messages"
    __table_args__ = (
        CheckConstraint(
            f"role IN ('{ROLE_USER}', '{ROLE_ASSISTANT}')", name="ck_chat_messages_role"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(ROLE_MAX_LENGTH), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class ChatMemoryFact(Base):
    """A durable fact about the operator or the system the assistant should keep.

    Survives clearing the history: the source message link is nulled, the
    fact stays. `content_key` is the normalised text and is unique, which is
    how a fact the model extracts twice is stored once.
    """

    __tablename__ = "chat_memory"
    __table_args__ = (UniqueConstraint("content_key", name="uq_chat_memory_content_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_key: Mapped[str] = mapped_column(String(FACT_KEY_MAX_LENGTH), nullable=False)
    source_message_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("chat_messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
