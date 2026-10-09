# [review:need-review] chat-memory
# summary: /api/chat — read, send and clear the thread; list, add and delete
# memory facts. Memory extraction runs as a background task after each reply.
"""FastAPI router for the operator chat.

The reply is synchronous: the endpoint returns the assistant message. Memory
extraction is not on that path — it runs as a background task on its own
session after the response is sent, so a slow second call never delays the
answer. A model that does not answer is 503; the operator's message is stored
either way and shows up on the next history read.
"""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.api import complete_text
from src.chat import repo, services
from src.chat.repo import MAX_MESSAGES_LIMIT, SqlChatStore, StoredMessage
from src.chat.schemas import (
    AddFactDTO,
    ChatMessageDTO,
    DeletedDTO,
    MemoryFactDTO,
    SendMessageDTO,
)
from src.chat.snapshot import build_snapshot
from src.shared.config import get_settings
from src.shared.db.session import get_session, get_sessionmaker

DEFAULT_MESSAGES_LIMIT = 200

router = APIRouter(tags=["chat"], prefix="/chat")


@router.get("/messages", response_model=list[ChatMessageDTO])
async def read_messages(
    limit: int = Query(DEFAULT_MESSAGES_LIMIT, ge=1, le=MAX_MESSAGES_LIMIT),
    session: AsyncSession = Depends(get_session),
) -> list[ChatMessageDTO]:
    """The last `limit` messages, oldest first."""
    stored = await repo.list_recent_messages(session, limit)
    return [ChatMessageDTO.from_stored(msg) for msg in stored]


@router.post("/messages", response_model=ChatMessageDTO)
async def send_message(
    payload: SendMessageDTO,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> ChatMessageDTO:
    """Store the operator's message and return the assistant's answer."""
    model = get_settings().chat_model
    snapshot = await _snapshot()
    try:
        turn = await services.reply(
            SqlChatStore(session),
            payload.content,
            complete=complete_text,
            model=model,
            snapshot=snapshot,
        )
    except services.ChatUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Chat model unavailable ({model}): {exc}. Your message was saved.",
        ) from exc
    background.add_task(_remember, payload.content, turn.assistant, model)
    return ChatMessageDTO.from_stored(turn.assistant)


@router.delete("/messages", response_model=DeletedDTO)
async def clear_messages(session: AsyncSession = Depends(get_session)) -> DeletedDTO:
    """Delete the whole thread. Memory facts stay."""
    return DeletedDTO(deleted=await repo.clear_messages(session))


@router.get("/memory", response_model=list[MemoryFactDTO])
async def read_memory(session: AsyncSession = Depends(get_session)) -> list[MemoryFactDTO]:
    """Every remembered fact, oldest first."""
    return [MemoryFactDTO.from_stored(fact) for fact in await repo.list_facts(session)]


@router.post("/memory", response_model=MemoryFactDTO, status_code=status.HTTP_201_CREATED)
async def add_memory(
    payload: AddFactDTO, session: AsyncSession = Depends(get_session)
) -> MemoryFactDTO:
    """Remember a fact the operator typed. 409 when it is already remembered."""
    fact = await services.add_manual_fact(SqlChatStore(session), payload.content)
    if fact is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This fact is already remembered."
        )
    return MemoryFactDTO.from_stored(fact)


@router.delete("/memory/{fact_id}", response_model=DeletedDTO)
async def delete_memory(fact_id: int, session: AsyncSession = Depends(get_session)) -> DeletedDTO:
    """Forget one fact."""
    if not await repo.delete_fact(session, fact_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"unknown memory fact: {fact_id}"
        )
    return DeletedDTO(deleted=1)


async def _snapshot() -> str:
    """The live snapshot, read on its own session so a failed section cannot
    leave the chat's session in an aborted transaction."""
    async with get_sessionmaker()() as session:
        return await build_snapshot(session)


async def _remember(user_content: str, assistant: StoredMessage, model: str) -> None:
    async with get_sessionmaker()() as session:
        await services.remember(
            SqlChatStore(session),
            complete=complete_text,
            model=model,
            user_content=user_content,
            assistant=assistant,
        )
