# [review:need-review] chat-memory
# summary: the chat's logic — prompt assembly from memory, live snapshot and
# the last N messages; one reply per message; fact extraction with dedupe.
"""What happens when the operator sends a message.

`reply` stores the message, assembles the prompt and asks the model once. A
model that does not answer raises `ChatUnavailableError` — the operator's
message is already on disk and stays there. `remember` runs after a reply: a
second short call asks for at most `MAX_FACTS_PER_TURN` durable facts as a
JSON list and stores the ones whose normalised text is new. Extraction never
fails loudly; losing a fact is cheaper than losing a reply.

Both take the store and the model as arguments, which is what lets the unit
tests run them without a database or a provider.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from src.chat.models import FACT_KEY_MAX_LENGTH, ROLE_ASSISTANT, ROLE_USER
from src.chat.repo import StoredFact, StoredMessage

logger = logging.getLogger(__name__)

# Short-term memory: how many of the latest messages (both roles) reach the
# model. Twenty is ten exchanges — enough to follow a thread of thought.
HISTORY_MESSAGES = 20

# One message in the prompt. A pasted log longer than this is cut, not dropped.
MAX_PROMPT_MESSAGE_CHARS = 8_000

# Long-term memory injected into every prompt. The newest facts win the cap.
MAX_FACTS_IN_PROMPT = 100

# Facts extracted per reply, and the width of one fact.
MAX_FACTS_PER_TURN = 3
MAX_FACT_CHARS = 300

# What the extraction call sees of the exchange it reads.
MAX_EXTRACTION_INPUT_CHARS = 4_000

SYSTEM_PROMPT = (
    "You are the operator's assistant inside hedge1, an automated news-driven "
    "CFD trading system (news -> LLM consilium -> risk -> Capital.com orders). "
    "The operator is the system's single owner. Discuss the system, markets, "
    "news, open positions and reports frankly and concisely. Answer in the "
    "operator's language. Use Markdown when it helps. Figures about the system "
    "must come from the snapshot below; say so when the snapshot lacks them "
    "instead of guessing."
)
MEMORY_HEADER = "## What you remember about the operator"
NO_MEMORY = "(nothing yet)"
SNAPSHOT_HEADER = "## Live system snapshot"
NO_SNAPSHOT = "(unavailable)"

EXTRACTION_PROMPT = (
    "You maintain the long-term memory of an assistant. Read the exchange "
    "below and return durable facts worth remembering across conversations: "
    "the operator's preferences, rules, goals, constraints, or stable facts "
    "about their setup. Ignore small talk, transient market data and anything "
    f"already in the known facts. Return at most {MAX_FACTS_PER_TURN} short, "
    "self-contained statements as a JSON array of strings, in the operator's "
    "language. Return [] when there is nothing new. Output only the JSON."
)

_WHITESPACE = re.compile(r"\s+")
_TRAILING_PUNCT = ".;,!"


class ChatUnavailableError(Exception):
    """The model gave no usable answer; the operator's message is stored."""


class Reply(Protocol):
    """What a completion hands back. Only the text matters here."""

    @property
    def content(self) -> str: ...


class CompleteFn(Protocol):
    """`analysis.api.complete_text`'s shape."""

    async def __call__(self, messages: list[dict[str, str]], *, model: str) -> Reply | None: ...


class ChatStore(Protocol):
    """Where the thread and the memory live."""

    async def add_message(self, role: str, content: str) -> StoredMessage: ...

    async def recent_messages(self, limit: int) -> list[StoredMessage]: ...

    async def list_facts(self) -> list[StoredFact]: ...

    async def add_fact(
        self, content: str, *, content_key: str, source_message_id: int | None
    ) -> StoredFact | None: ...


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """One exchange as stored."""

    user: StoredMessage
    assistant: StoredMessage


def build_messages(
    *,
    facts: Sequence[StoredFact],
    history: Sequence[StoredMessage],
    snapshot: str,
) -> list[dict[str, str]]:
    """The full prompt: system (persona + memory + snapshot), then the history."""
    kept = list(facts)[-MAX_FACTS_IN_PROMPT:]
    memory = "\n".join(f"- {fact.content}" for fact in kept) or NO_MEMORY
    system = "\n\n".join(
        (
            SYSTEM_PROMPT,
            f"{MEMORY_HEADER}\n{memory}",
            f"{SNAPSHOT_HEADER}\n{snapshot.strip() or NO_SNAPSHOT}",
        )
    )
    return [{"role": "system", "content": system}] + [
        {"role": msg.role, "content": msg.content[:MAX_PROMPT_MESSAGE_CHARS]} for msg in history
    ]


async def reply(
    store: ChatStore,
    content: str,
    *,
    complete: CompleteFn,
    model: str,
    snapshot: str,
) -> ChatTurn:
    """Store the operator's message, ask the model, store and return its answer.

    Raises `ChatUnavailableError` when the model fails or answers with nothing;
    the operator's message is stored either way.
    """
    user = await store.add_message(ROLE_USER, content)
    history = await store.recent_messages(HISTORY_MESSAGES)
    facts = await store.list_facts()
    messages = build_messages(facts=facts, history=history, snapshot=snapshot)
    try:
        answer = await complete(messages, model=model)
    except Exception as exc:
        logger.warning("chat_reply_failed model=%s", model, exc_info=True)
        raise ChatUnavailableError(f"the model call failed: {exc}") from exc
    if answer is None or not answer.content.strip():
        logger.warning("chat_reply_empty model=%s", model)
        raise ChatUnavailableError("the model returned no answer")
    assistant = await store.add_message(ROLE_ASSISTANT, answer.content.strip())
    return ChatTurn(user=user, assistant=assistant)


async def remember(
    store: ChatStore,
    *,
    complete: CompleteFn,
    model: str,
    user_content: str,
    assistant: StoredMessage,
) -> list[StoredFact]:
    """Extract up to `MAX_FACTS_PER_TURN` new facts from one exchange and store them.

    Returns what was stored. Any failure — provider, parse, store — is logged
    and yields an empty list; extraction is a side channel of the reply.
    """
    try:
        known = await store.list_facts()
        messages = _extraction_messages(known, user_content, assistant.content)
        answer = await complete(messages, model=model)
        if answer is None:
            return []
        known_keys = {normalize_fact(fact.content) for fact in known}
        stored: list[StoredFact] = []
        for candidate in parse_facts(answer.content):
            key = normalize_fact(candidate)
            if not key or key in known_keys:
                continue
            known_keys.add(key)
            fact = await store.add_fact(candidate, content_key=key, source_message_id=assistant.id)
            if fact is not None:
                stored.append(fact)
        return stored
    except Exception:
        logger.warning("chat_memory_extraction_failed message_id=%s", assistant.id, exc_info=True)
        return []


async def add_manual_fact(store: ChatStore, content: str) -> StoredFact | None:
    """Store a fact the operator typed; None when it is already remembered."""
    text = _clean_fact(content)
    key = normalize_fact(text)
    if not key:
        return None
    return await store.add_fact(text, content_key=key, source_message_id=None)


def parse_facts(raw: str) -> list[str]:
    """The facts in a model's answer: a JSON list of strings, possibly wrapped.

    Accepts a bare list, a list inside prose or a code fence, and
    `{"facts": [...]}`. Anything else is no facts. Non-string items are
    skipped, each fact is trimmed to `MAX_FACT_CHARS`, the list to
    `MAX_FACTS_PER_TURN`.
    """
    items = _json_list(raw)
    facts = [_clean_fact(item) for item in items if isinstance(item, str)]
    return [fact for fact in facts if fact][:MAX_FACTS_PER_TURN]


def normalize_fact(text: str) -> str:
    """Dedupe key: case-folded, whitespace collapsed, trailing punctuation dropped."""
    collapsed = _WHITESPACE.sub(" ", text).strip().rstrip(_TRAILING_PUNCT).strip()
    return collapsed.casefold()[:FACT_KEY_MAX_LENGTH]


def _clean_fact(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()[:MAX_FACT_CHARS]


def _json_list(raw: str) -> list[object]:
    for candidate in (raw, _between(raw, "[", "]"), _between(raw, "{", "}")):
        if not candidate:
            continue
        try:
            parsed: object = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            parsed = parsed.get("facts")
        if isinstance(parsed, list):
            return parsed
    return []


def _between(raw: str, opening: str, closing: str) -> str:
    start, end = raw.find(opening), raw.rfind(closing)
    return raw[start : end + 1] if 0 <= start < end else ""


def _extraction_messages(
    known: Sequence[StoredFact], user_content: str, assistant_content: str
) -> list[dict[str, str]]:
    kept = list(known)[-MAX_FACTS_IN_PROMPT:]
    known_text = "\n".join(f"- {fact.content}" for fact in kept) or NO_MEMORY
    exchange = (
        f"Known facts:\n{known_text}\n\n"
        f"Operator:\n{user_content[:MAX_EXTRACTION_INPUT_CHARS]}\n\n"
        f"Assistant:\n{assistant_content[:MAX_EXTRACTION_INPUT_CHARS]}"
    )
    return [
        {"role": "system", "content": EXTRACTION_PROMPT},
        {"role": "user", "content": exchange},
    ]
