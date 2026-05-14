"""Public Protocol for the `orchestrator` module (ADR-0003)."""

from __future__ import annotations

from typing import Protocol


class OrchestratorService(Protocol):
    async def run_hourly_chain(self) -> None: ...
