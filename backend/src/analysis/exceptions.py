"""Typed LLM-tier exceptions surfaced to the service layer.

Adapters may raise these to distinguish *recoverable failure modes* (timeout,
malformed response) from generic transport errors. The service-layer error
matrix (see `services.AnalysisServiceImpl`) maps them to `Outcome.fail(...)`
with a structured reason rather than propagating.
"""

from __future__ import annotations


class LLMTimeoutError(Exception):
    """The LLM call did not respond within the per-call timeout."""


class LLMValidationError(Exception):
    """The LLM responded but the payload could not be parsed/validated
    (missing field, wrong type, JSON decode error)."""
