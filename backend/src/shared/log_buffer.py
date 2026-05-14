"""In-memory ring buffer of recent log records, served via GET /api/logs.

Per ADR-0016 logs are stdout-only (no `errors` table) — this buffer is an
*observation* surface for the dashboard, not durable storage. On process
restart it is empty by design.
"""

from __future__ import annotations

import logging
import traceback
from collections import deque
from datetime import UTC, datetime
from typing import Any, Final

_BUFFER_SIZE: Final[int] = 500

# deque append/popleft are atomic in CPython, safe across asyncio tasks
# without explicit locking.
_BUFFER: deque[dict[str, Any]] = deque(maxlen=_BUFFER_SIZE)

# Standard LogRecord attributes — everything else is treated as a user-supplied
# `extra=` field and forwarded to the API consumer.
_STANDARD_ATTRS: frozenset[str] = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "message",
        "taskName",
    }
)


class RingBufferHandler(logging.Handler):
    """Captures every log record into the module-level ring buffer."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            extras = {
                key: value
                for key, value in record.__dict__.items()
                if key not in _STANDARD_ATTRS and not key.startswith("_")
            }
            # logger.exception(...) attaches exc_info; format it explicitly so
            # the trace ends up in the buffer (UI doesn't run a logging.Formatter).
            if record.exc_info:
                extras["traceback"] = "".join(traceback.format_exception(*record.exc_info))
            elif record.exc_text:
                extras["traceback"] = record.exc_text
            _BUFFER.append(
                {
                    "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                    "extras": extras,
                }
            )
        except Exception:
            self.handleError(record)


def get_recent_logs(
    limit: int = _BUFFER_SIZE, min_level: int = logging.NOTSET
) -> list[dict[str, Any]]:
    """Return up to `limit` most recent records, optionally filtered by level."""
    if min_level <= logging.NOTSET:
        records = list(_BUFFER)
    else:
        level_lookup = logging.getLevelNamesMapping()
        records = [r for r in _BUFFER if level_lookup.get(r["level"], 0) >= min_level]
    return records[-limit:]


def clear_buffer() -> None:
    """Test helper — wipe the ring buffer."""
    _BUFFER.clear()
