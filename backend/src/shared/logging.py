"""Structured JSON logging per ADR-0016.

Single stdout channel, no PII in logs, no `errors` table. Every record is
emitted as one JSON line containing `timestamp`, `level`, `logger`, `message`,
plus any explicit `extra=` fields callers passed in.
"""

from __future__ import annotations

import logging
import sys

from pythonjsonlogger.json import JsonFormatter

from src.shared.config import get_settings
from src.shared.log_buffer import RingBufferHandler

_CONFIGURED = False


def configure_logging() -> None:
    """Idempotently install a JSON formatter on the root logger.

    Two handlers are attached:
    - StreamHandler → stdout (JSON, scraped by docker / journald)
    - RingBufferHandler → in-memory ring buffer (served by GET /api/logs)
    """
    global _CONFIGURED
    if _CONFIGURED:
        return

    settings = get_settings()
    stdout_handler = logging.StreamHandler(stream=sys.stdout)
    stdout_handler.setFormatter(
        JsonFormatter(
            fmt="%(asctime)s %(levelname)s %(name)s %(message)s",
            rename_fields={"asctime": "timestamp", "levelname": "level", "name": "logger"},
        )
    )

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(stdout_handler)
    root.addHandler(RingBufferHandler())
    root.setLevel(settings.log_level.upper())

    # Tame third-party chatter — we already log every HTTP request via
    # HttpAccessLogMiddleware; httpx's per-request INFO line just duplicates it.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    """Return a logger; configures root JSON output on first call."""
    configure_logging()
    return logging.getLogger(name)
