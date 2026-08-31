# [review:need-review] selfreview-04
# summary: consilium seats — veto frequency, concessions (argued a direction,
# then abstained) and the confidence distribution, one row per seat.
"""How each seat of the consilium behaves.

Three seats discuss, then vote, and one of them can veto the other two. The
report already counts what the consilium *decided*; this group asks whether
the arrangement is working — how often the critic's veto fires, how confident
each seat is when it votes, and how often a seat argues a direction in the
discussion and then does not vote for it.

**What a concession is.** A seat concedes when, in one synthesis, its own
turns name exactly one tradeable direction and its final verdict is not that
direction — in practice, an abstention after having argued a case. Three
decisions make that definition precise, and each of them is a decision:

  * *Exactly one.* A seat that names both BUY and SELL is surveying the
    options, not holding a position, and giving one up is not what it did.
  * *Uppercase only.* `BUY` and `SELL` are the protocol's own vocabulary, the
    tokens the seats are instructed in. Matching case-insensitively would
    count the ordinary English verb — "investors buy the dip" is not a stance.
  * *The transcript, not the intent.* This reads what a seat wrote, not what
    it meant. "The case for BUY is weak" is counted the same as "I argue for
    BUY", so the number is an upper bound on real concessions — read it as
    "at most this often", never as an exact count.

The match runs inside Postgres, so no transcript crosses the wire: the
patterns are module constants handed to a regex operator, which keeps the rule
here and the scan there.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from itertools import pairwise
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.models import AssetSynthesis, ConsiliumTurn, ConsiliumVerdict
from src.reports.metrics.common import share
from src.reports.metrics.divergence import TRADEABLE_DIRECTIONS

# Word-boundary patterns for the two tradeable directions, in the protocol's
# uppercase. `\y` is Postgres' word boundary; the match is case-sensitive on
# purpose (see the module docstring).
_BUY_PATTERN = r"\yBUY\y"
_SELL_PATTERN = r"\ySELL\y"

# Confidence bands, as the upper edges between them. Moving a band is a change
# to this tuple; the labels are derived from it so the two cannot drift apart.
CONFIDENCE_BUCKET_EDGES: tuple[float, ...] = (0.5, 0.7, 0.9)

# Confidence is NUMERIC(5, 4); an average is rounded to the same scale so two
# collections of one period produce the same number.
_CONFIDENCE_DIGITS = 4


def _bucket_labels(edges: tuple[float, ...]) -> tuple[str, ...]:
    """Band names built from the edges, so a moved edge renames its band."""
    labels = [f"<{edges[0]:.2f}"]
    labels.extend(f"{low:.2f}-{high:.2f}" for low, high in pairwise(edges))
    labels.append(f">={edges[-1]:.2f}")
    return tuple(labels)


CONFIDENCE_BUCKET_LABELS: tuple[str, ...] = _bucket_labels(CONFIDENCE_BUCKET_EDGES)


@dataclass(frozen=True, slots=True)
class SeatBehaviour:
    """One seat's conduct over the period.

    `veto_pct` is the share of this seat's verdicts that carried a veto — for
    every seat but the critic it is structurally zero, and seeing that is how
    a veto stamped on the wrong seat would show up.

    `concession_pct` is the share of this seat's *abstentions* that followed an
    argued direction, which is the readable form of the question: when this
    seat declined to vote, how often had it already made a case?
    """

    seat: str
    verdicts: int
    vetoes: int
    veto_pct: float | None
    directional: int
    abstentions: int
    concessions: int
    concession_pct: float | None
    confidence_scored: int
    avg_confidence: float | None
    min_confidence: float | None
    max_confidence: float | None
    confidence_buckets: tuple[tuple[str, int], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "seat": self.seat,
            "verdicts": self.verdicts,
            "vetoes": self.vetoes,
            "veto_pct": self.veto_pct,
            "directional": self.directional,
            "abstentions": self.abstentions,
            "concessions": self.concessions,
            "concession_pct": self.concession_pct,
            "confidence_scored": self.confidence_scored,
            "avg_confidence": self.avg_confidence,
            "min_confidence": self.min_confidence,
            "max_confidence": self.max_confidence,
            "confidence_buckets": [
                {"label": label, "count": count}
                for label, count in self.confidence_buckets
            ],
        }


@dataclass(frozen=True, slots=True)
class Seats:
    """The consilium seen from the seats rather than from its decisions.

    `by_seat` is ordered by seat name, not by activity: a seat that stopped
    voting keeps its row in the same place instead of sliding down the table.
    `bucket_labels` travels once at the group level so the UI has a column
    order even in a period where no seat voted at all.
    """

    syntheses: int
    verdicts: int
    bucket_labels: tuple[str, ...]
    by_seat: tuple[SeatBehaviour, ...]

    def seat(self, name: str) -> SeatBehaviour:
        """One seat's row. Raises `KeyError` when the seat did not vote."""
        for entry in self.by_seat:
            if entry.seat == name:
                return entry
        raise KeyError(name)

    def as_dict(self) -> dict[str, Any]:
        return {
            "syntheses": self.syntheses,
            "verdicts": self.verdicts,
            "bucket_labels": list(self.bucket_labels),
            "by_seat": [entry.as_dict() for entry in self.by_seat],
        }


@dataclass(slots=True)
class _Tally:
    """Mutable running totals for one seat while the rows are walked."""

    verdicts: int = 0
    vetoes: int = 0
    directional: int = 0
    abstentions: int = 0
    concessions: int = 0
    confidences: list[float] = field(default_factory=list)


async def collect_seats(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> Seats:
    """One row per seat that voted in the period.

    Two queries: the verdicts, and — per (synthesis, seat) — whether that
    seat's turns named BUY, SELL, or both. The second is an aggregate, so the
    transcript itself never leaves the database.
    """
    argued = await _directions_argued(session, period_start, period_end)
    rows = await session.execute(
        select(
            ConsiliumVerdict.synthesis_id,
            ConsiliumVerdict.agent,
            ConsiliumVerdict.direction,
            ConsiliumVerdict.confidence,
            ConsiliumVerdict.has_veto,
        )
        .join(AssetSynthesis, AssetSynthesis.id == ConsiliumVerdict.synthesis_id)
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
        )
    )

    tallies: dict[str, _Tally] = {}
    syntheses: set[int] = set()
    verdicts = 0
    for synthesis_id, agent, direction, confidence, has_veto in rows:
        verdicts += 1
        syntheses.add(int(synthesis_id))
        tally = tallies.setdefault(str(agent), _Tally())
        tally.verdicts += 1
        if has_veto:
            tally.vetoes += 1
        if direction in TRADEABLE_DIRECTIONS:
            tally.directional += 1
        else:
            tally.abstentions += 1
            if argued.get((int(synthesis_id), str(agent))) is not None:
                tally.concessions += 1
        if confidence is not None:
            tally.confidences.append(float(Decimal(confidence)))

    return Seats(
        syntheses=len(syntheses),
        verdicts=verdicts,
        bucket_labels=CONFIDENCE_BUCKET_LABELS,
        by_seat=tuple(
            _behaviour(seat, tally) for seat, tally in sorted(tallies.items())
        ),
    )


async def _directions_argued(
    session: AsyncSession, period_start: datetime, period_end: datetime
) -> dict[tuple[int, str], str | None]:
    """The one direction each seat argued per synthesis, or `None` for no stance.

    `None` covers both halves of "took no position": a seat that named neither
    direction, and one that named both. The caller only asks whether there was
    a single argued direction, so the two collapse into the same answer here.
    """
    named_buy = func.bool_or(ConsiliumTurn.content.regexp_match(_BUY_PATTERN))
    named_sell = func.bool_or(ConsiliumTurn.content.regexp_match(_SELL_PATTERN))
    rows = await session.execute(
        select(ConsiliumTurn.synthesis_id, ConsiliumTurn.agent, named_buy, named_sell)
        .join(AssetSynthesis, AssetSynthesis.id == ConsiliumTurn.synthesis_id)
        .where(
            AssetSynthesis.created_at >= period_start,
            AssetSynthesis.created_at < period_end,
        )
        .group_by(ConsiliumTurn.synthesis_id, ConsiliumTurn.agent)
    )
    argued: dict[tuple[int, str], str | None] = {}
    for synthesis_id, agent, buy, sell in rows:
        if bool(buy) == bool(sell):
            argued[(int(synthesis_id), str(agent))] = None
            continue
        argued[(int(synthesis_id), str(agent))] = "BUY" if buy else "SELL"
    return argued


def _behaviour(seat: str, tally: _Tally) -> SeatBehaviour:
    scores = tally.confidences
    return SeatBehaviour(
        seat=seat,
        verdicts=tally.verdicts,
        vetoes=tally.vetoes,
        veto_pct=share(tally.vetoes, tally.verdicts or None),
        directional=tally.directional,
        abstentions=tally.abstentions,
        concessions=tally.concessions,
        concession_pct=share(tally.concessions, tally.abstentions or None),
        confidence_scored=len(scores),
        avg_confidence=(
            None if not scores else round(sum(scores) / len(scores), _CONFIDENCE_DIGITS)
        ),
        min_confidence=min(scores, default=None),
        max_confidence=max(scores, default=None),
        confidence_buckets=_buckets(scores),
    )


def _buckets(scores: list[float]) -> tuple[tuple[str, int], ...]:
    """Confidences dropped into the declared bands, in the declared order."""
    counts = dict.fromkeys(CONFIDENCE_BUCKET_LABELS, 0)
    for score in scores:
        counts[CONFIDENCE_BUCKET_LABELS[_band(score)]] += 1
    return tuple((label, counts[label]) for label in CONFIDENCE_BUCKET_LABELS)


def _band(score: float) -> int:
    """Index of the band a score falls in; each edge opens the band above it."""
    for index, edge in enumerate(CONFIDENCE_BUCKET_EDGES):
        if score < edge:
            return index
    return len(CONFIDENCE_BUCKET_EDGES)
