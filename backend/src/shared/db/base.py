"""Declarative base for all SQLAlchemy 2.0 ORM models.

Per ADR-0002 each module owns its own `models.py` that imports `Base` from
here; per ADR-0017 there is a single migration chain in `alembic/versions/`
covering every module's tables.
"""

from __future__ import annotations

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base. All `Mapped[]` models inherit from this."""
