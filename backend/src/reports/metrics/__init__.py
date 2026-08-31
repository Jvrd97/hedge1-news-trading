# [review:need-review] selfreview-04
# summary: the metrics package facade — one import path for every group, so a
# caller sees `collect_metrics` and never the module a counter lives in.
"""What the system did over a period, as numbers.

Six groups; the rest arrive in later slices.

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
from src.reports.metrics.speed import (
    LATENCY_STAGE_CLASSIFICATION,
    LATENCY_STAGE_SYNTHESIS,
    LATENCY_STAGES,
    MAX_SLOWEST_CALLS,
    SlowCall,
    Speed,
    StageLatency,
)

__all__ = [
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
    "FUNNEL_STAGES",
    "LATENCY_STAGES",
    "LATENCY_STAGE_CLASSIFICATION",
    "LATENCY_STAGE_SYNTHESIS",
    "MAX_COST_MODELS",
    "MAX_COST_RUNS",
    "MAX_DIVERGENCE_CASES",
    "MAX_DUPLICATE_CLUSTERS",
    "MAX_SLOWEST_CALLS",
    "REFUSAL_REASONS",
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
    "ReportMetrics",
    "RunCost",
    "SlowCall",
    "Speed",
    "StageLatency",
    "collect_metrics",
]
