# [review:need-review] selfreview-04
# summary: the metrics package facade — one import path for every group, so a
# caller sees `collect_metrics` and never the module a counter lives in.
"""What the system did over a period, as numbers.

Nine groups — the full set the self-review asked for.

**The loss funnel.** Six stages, each counted in its own table, each narrowed
by the same half-open window `[period_start, period_end)`. The interesting
number is not any single stage but the drop between two: that is where the
system spent work and got nothing.

**Decision reasons.** The consilium's aggregation rule tags every verdict —
`veto`, `scatter`, `no_votes`, `prices_missing`, `unanimous`, `majority`. The
tag is not a column: the moderator writes it into
`asset_synthesis.raw_response` under the key `decision` (ADR-0026), and that
is where these counters read it from. A synthesis written by the single-agent
synthesizer carries no such key and is counted as `unrecorded`, so the
counters always add up to the number of syntheses in the period.

**Stage divergence.** Stage 1 reads one article and names a direction; stage 2
reads every article of one asset in one tick and speaks for the asset. Where
the two disagree, stage-1 work was paid for and discarded. Counters alone
cannot be looked into, so this group also carries the individual cases — asset,
run, and both sides.

**Duplicate stories.** Ingestion deduplicates on `news.url_hash` alone, so
eight outlets retelling one filing enter as eight independent facts and the
consilium reads them as eight confirmations. This group measures the gap
between articles and distinguishable stories. It measures only: fixing the
deduplication is a separate ticket.

**Money.** `llm_calls` is the ledger — the filter, the classifier and every
consilium turn write a row there. `news_classifications.cost_usd` and
`asset_synthesis.cost_usd` hold copies of the same spend, and adding them in
is how a run gets billed twice, so this group reads the ledger and nothing
else.

**Speed.** A whole tick is `orchestrator_runs.finished_at - started_at`. Per
stage, the only clock the schema keeps is `latency_ms` on
`news_classifications` and `asset_synthesis` — `llm_calls` has no duration
column — so the slowest calls are read from those two tables.

**Reliability.** Failed runs, refused executions and intents that never became
an attempt, each carrying the text the system recorded about it. A counter of
failures is what the dashboard already shows; the reason is what makes it
actionable.

**Trading result.** Win rate, realized P&L, time in position and the
take-profit / stop-loss split, over the trades *closed* in the period. It is
the only group that measures outcome rather than work, and the only one that
can honestly say "no data" — with nothing closed, there is no result to state.

**Seat behaviour.** The consilium seen from its seats: how often the critic's
veto fires, how often a seat argues a direction and then abstains, and how
confident each seat is when it votes.

Everything here is a `SELECT`. No clock is read, no row is written, and the
answer depends only on the period and the rows in it — collecting the same
period twice returns the same numbers. Every list is capped by a named
constant and says when it was cut, so one pathological period cannot push an
unbounded payload into `system_reports.metrics`.

One group per module, one entry point for all of them: callers import
`collect_metrics` from here and never learn which module a counter lives in.
"""

from __future__ import annotations

from src.reports.metrics.collector import ReportMetrics, collect_metrics
from src.reports.metrics.cost import (
    COST_STAGE_CLASSIFIER,
    COST_STAGE_CONSILIUM,
    COST_STAGE_FILTER,
    COST_STAGE_OTHER,
    COST_STAGES,
    MAX_COST_MODELS,
    MAX_COST_RUNS,
    Cost,
    CostBucket,
    RunCost,
)
from src.reports.metrics.divergence import (
    DIRECTION_NONE,
    DIVERGENCE_DROPPED,
    DIVERGENCE_FLIPPED,
    DIVERGENCE_INVENTED,
    DIVERGENCE_KINDS,
    MAX_DIVERGENCE_CASES,
    Divergence,
    DivergenceCase,
)
from src.reports.metrics.duplicates import (
    DUPLICATE_WINDOW,
    MAX_DUPLICATE_CLUSTERS,
    DuplicateCluster,
    Duplicates,
)
from src.reports.metrics.funnel import FUNNEL_STAGES, Funnel, FunnelStage
from src.reports.metrics.refusals import (
    REFUSAL_REASONS,
    UNRECORDED_REASON,
    Refusals,
)
from src.reports.metrics.reliability import (
    MAX_FAILED_RUNS,
    MAX_FAILURE_REASONS,
    MAX_REASON_CHARS,
    MAX_TRADE_FAILURES,
    RUN_STATUS_OTHER,
    RUN_STATUSES,
    TRADE_STATUSES,
    UNRECORDED_FAILURE,
    Reliability,
    RunFailure,
    TradeFailure,
)
from src.reports.metrics.seats import (
    CONFIDENCE_BUCKET_EDGES,
    CONFIDENCE_BUCKET_LABELS,
    SeatBehaviour,
    Seats,
)
from src.reports.metrics.speed import (
    LATENCY_STAGE_CLASSIFICATION,
    LATENCY_STAGE_SYNTHESIS,
    LATENCY_STAGES,
    MAX_SLOWEST_CALLS,
    SlowCall,
    Speed,
    StageLatency,
)
from src.reports.metrics.trading import (
    EXIT_KINDS,
    EXIT_OTHER,
    EXIT_STOP_LOSS,
    EXIT_TAKE_PROFIT,
    Trading,
)

__all__ = [
    "CONFIDENCE_BUCKET_EDGES",
    "CONFIDENCE_BUCKET_LABELS",
    "COST_STAGES",
    "COST_STAGE_CLASSIFIER",
    "COST_STAGE_CONSILIUM",
    "COST_STAGE_FILTER",
    "COST_STAGE_OTHER",
    "DIRECTION_NONE",
    "DIVERGENCE_DROPPED",
    "DIVERGENCE_FLIPPED",
    "DIVERGENCE_INVENTED",
    "DIVERGENCE_KINDS",
    "DUPLICATE_WINDOW",
    "EXIT_KINDS",
    "EXIT_OTHER",
    "EXIT_STOP_LOSS",
    "EXIT_TAKE_PROFIT",
    "FUNNEL_STAGES",
    "LATENCY_STAGES",
    "LATENCY_STAGE_CLASSIFICATION",
    "LATENCY_STAGE_SYNTHESIS",
    "MAX_COST_MODELS",
    "MAX_COST_RUNS",
    "MAX_DIVERGENCE_CASES",
    "MAX_DUPLICATE_CLUSTERS",
    "MAX_FAILED_RUNS",
    "MAX_FAILURE_REASONS",
    "MAX_REASON_CHARS",
    "MAX_SLOWEST_CALLS",
    "MAX_TRADE_FAILURES",
    "REFUSAL_REASONS",
    "RUN_STATUSES",
    "RUN_STATUS_OTHER",
    "TRADE_STATUSES",
    "UNRECORDED_FAILURE",
    "UNRECORDED_REASON",
    "Cost",
    "CostBucket",
    "Divergence",
    "DivergenceCase",
    "DuplicateCluster",
    "Duplicates",
    "Funnel",
    "FunnelStage",
    "Refusals",
    "Reliability",
    "ReportMetrics",
    "RunCost",
    "RunFailure",
    "SeatBehaviour",
    "Seats",
    "SlowCall",
    "Speed",
    "StageLatency",
    "TradeFailure",
    "Trading",
    "collect_metrics",
]
