"""Module-level semaphores for the parallel analysis wave (slice 2).

Two lazy `asyncio.Semaphore`s — one for OpenAI calls, one for Qwen — sized
from the corresponding settings on first use. Single shared semaphore per
provider keeps the per-tick parallel fan-out bounded without needing to
thread a primitive through every adapter call.

`reset()` clears the cached instances so tests can rebuild them after
monkeypatching the settings.
"""

from __future__ import annotations

import asyncio

from src.shared.config import get_settings

_openai_sem: asyncio.Semaphore | None = None
_qwen_sem: asyncio.Semaphore | None = None
_db_sem: asyncio.Semaphore | None = None


def openai_semaphore() -> asyncio.Semaphore:
    global _openai_sem
    if _openai_sem is None:
        _openai_sem = asyncio.Semaphore(
            get_settings().analysis_openai_concurrency
        )
    return _openai_sem


def qwen_semaphore() -> asyncio.Semaphore:
    global _qwen_sem
    if _qwen_sem is None:
        _qwen_sem = asyncio.Semaphore(get_settings().analysis_qwen_concurrency)
    return _qwen_sem


def db_semaphore() -> asyncio.Semaphore:
    """Bound how many wave-1 coroutines hold a DB session simultaneously.

    Keeps the analysis fan-out below the engine pool ceiling so a wave with
    more news than pool_size + max_overflow does not time out on connection
    checkout (the prod cascade we hit on 2026-05-16: pool exhaustion -> 30s
    timeout -> outer httpx.AsyncClient close -> sibling coroutines fail with
    'Cannot send a request, as the client has been closed').
    """
    global _db_sem
    if _db_sem is None:
        _db_sem = asyncio.Semaphore(get_settings().analysis_db_concurrency)
    return _db_sem


def reset() -> None:
    """Clear cached semaphores. Tests call this after mutating settings."""
    global _openai_sem, _qwen_sem, _db_sem
    _openai_sem = None
    _qwen_sem = None
    _db_sem = None
