"""Public Protocol for the `health` module (ADR-0003).

Other modules and the FastAPI router consume `HealthService` — never
`services.HealthServiceImpl` directly — so that test doubles can satisfy the
same contract.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel


class HealthStatus(BaseModel):
    """DTO returned by the health endpoint."""

    status: str
    db: str


class HealthService(Protocol):
    async def check(self) -> HealthStatus: ...
