"""DTOs surfaced by the consilium turn-loop (consilium-02).

`Turn`, `Verdict`, and `ConsiliumResult` are pure value objects — they carry
no DB identity. The persistence layer maps each `Turn` to one
`consilium_turns` row + one `llm_calls` row (with `synthesis_id` set), and
each `Verdict` to one `consilium_verdicts` row.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from src.analysis.schemas import Synthesis


@dataclass(frozen=True)
class Turn:
    """One LLM exchange in the consilium loop.

    `turn_idx` is the position in the sequence (0-based). `role` mirrors the
    OpenAI chat-completions vocabulary ("system" / "user" / "assistant") so a
    transcript stays portable across analysts.
    """

    turn_idx: int
    agent: str
    role: str
    content: str
    model: str
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal
    raw_response: dict[str, Any] | None
    # The `[{role, content}, ...]` array submitted for this turn. On the CLI
    # transport this is the LOGICAL prompt, not the bytes piped to stdin — a
    # resumed session receives only the delta, so the wire content alone would
    # not reconstruct what the model saw.
    prompt_text: list[dict[str, str]] | None = None


@dataclass(frozen=True)
class ChatReply:
    """One free-form chat turn returned by an adapter (consilium-04).

    The moderator stamps `turn_idx`/`agent`/`role` when it folds this into a
    persisted `Turn`; the adapter only owns the model output + telemetry.
    """

    content: str
    model: str
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal
    raw_response: dict[str, Any] | None
    # What was actually submitted; see Turn.prompt_text.
    prompt_text: list[dict[str, str]] | None = None


@dataclass(frozen=True)
class VoteReply:
    """One agent's structured final verdict (consilium-04).

    `direction is None` encodes a NONE/abstain vote. Price fields are populated
    only by the coordinator (GPT) — the PRD keeps GPT as the TP/SL source while
    deferring "who forms prices" to a later slice; analyst/critic votes leave
    them None.
    """

    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    model: str
    tokens_in: int | None
    tokens_out: int | None
    cost_usd: Decimal
    raw_response: dict[str, Any] | None
    entry_price_estimate: Decimal | None = None
    take_profit_price: Decimal | None = None
    stop_loss_price: Decimal | None = None


@dataclass(frozen=True)
class Verdict:
    """One agent's final verdict for the synthesis under discussion.

    `direction is None` means the agent declined to vote (NONE / abstain);
    in that case `confidence` and `rationale` are typically None too.
    `has_veto` is reserved for slice 04's aggregation rule — single-agent
    scaffold always emits `False`.
    """

    agent: str
    direction: str | None
    confidence: Decimal | None
    rationale: str | None
    has_veto: bool = False


@dataclass(frozen=True)
class ConsiliumResult:
    """Outcome of one moderator.run() invocation.

    The aggregated `synthesis` is the value `_persist_synthesis` writes into
    `asset_synthesis`; `turns` and `verdicts` are persisted alongside in the
    same transaction. `degraded` flags a run that fell back to fewer analysts
    than configured (single-agent scaffold is always degraded against the
    eventual 3-analyst target).
    """

    synthesis: Synthesis
    turns: list[Turn]
    verdicts: list[Verdict]
    degraded: bool
    degraded_reason: str | None
