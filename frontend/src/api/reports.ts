// [review:need-review] selfreview-04
// summary: typed client for /api/reports — list the stored reports, open one,
// collect one by hand, and read the nine metric groups a report carries.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

/** Period shapes the backend knows how to collect. */
export type ReportType = "daily" | "weekly";

/** One row of the reports list. The metrics blob is not carried here. */
export interface ReportSummary {
  id: number;
  report_type: ReportType;
  /** ISO-8601 with offset. The period is half-open: `[start, end)`. */
  period_start: string;
  period_end: string;
  has_narrative: boolean;
  /** Decimal serialised as a string — never parse it for arithmetic. */
  cost_usd: string;
  created_at: string;
}

/** One funnel stage. `kept_pct` is the share of the previous stage. */
export interface FunnelStage {
  stage: string;
  count: number;
  kept_pct: number | null;
}

export interface ReasonCount {
  reason: string;
  count: number;
}

/** How many stage-1 classifications carried one direction. */
export interface DirectionCount {
  direction: string;
  count: number;
}

/** One asset in one run where the two analysis stages disagreed. */
export interface DivergenceCase {
  kind: string;
  run_id: number;
  asset: string;
  synthesis_id: number;
  stage1: DirectionCount[];
  stage2: string;
  created_at: string;
}

export interface Divergence {
  /** Every synthesis in the period; `agreed` plus the kinds add back up to it. */
  compared: number;
  agreed: number;
  by_kind: { kind: string; count: number }[];
  cases: DivergenceCase[];
  /** The case list was cut, not the counters. */
  truncated: boolean;
}

/** Articles the period treated as separate facts about one event. */
export interface DuplicateCluster {
  source: string;
  asset: string;
  size: number;
  first_published_at: string;
  last_published_at: string;
  sample_title: string;
}

export interface Duplicates {
  /** How close in time two articles must be to count as one story. */
  window_minutes: number;
  news: number;
  stories: number;
  duplicates: number;
  duplicate_pct: number | null;
  clusters: DuplicateCluster[];
  truncated: boolean;
}

/** Spend under one key — a stage, or a model. Money is a string, never a float. */
export interface CostBucket {
  key: string;
  calls: number;
  cost_usd: string;
}

export interface RunCost {
  run_id: number;
  calls: number;
  cost_usd: string;
}

export interface Cost {
  total_usd: string;
  calls: number;
  by_stage: CostBucket[];
  by_model: CostBucket[];
  by_run: RunCost[];
  /** Inside the total, outside `by_run`: calls written with no run stamp. */
  unattributed_usd: string;
  per_run_usd: string | null;
  per_signal_usd: string | null;
  per_trade_usd: string | null;
  truncated: boolean;
}

export interface StageLatency {
  stage: string;
  calls: number;
  total_ms: number;
  avg_ms: number | null;
  max_ms: number | null;
}

/** `run_id` is set only for a synthesis; a classification does not carry one. */
export interface SlowCall {
  stage: string;
  model: string;
  latency_ms: number;
  created_at: string;
  run_id: number | null;
  asset: string | null;
  news_id: number | null;
}

export interface Speed {
  runs: number;
  finished_runs: number;
  /** Still in flight when the report was collected — counted, never timed. */
  unfinished_runs: number;
  total_run_ms: number;
  avg_run_ms: number | null;
  max_run_ms: number | null;
  by_stage: StageLatency[];
  slowest_calls: SlowCall[];
}

/** One orchestrator tick that ended in `failed`, with what it reported. */
export interface RunFailure {
  run_id: number;
  started_at: string;
  finished_at: string | null;
  /** Truncated server-side; null means the run recorded no error text. */
  error: string | null;
}

/** One execution attempt the broker refused, with the reason it gave. */
export interface TradeFailure {
  trade_id: number;
  intent_id: number;
  asset: string;
  created_at: string;
  reason: string | null;
}

export interface StatusCount {
  status: string;
  count: number;
}

export interface Reliability {
  runs: number;
  by_status: StatusCount[];
  failed_runs: RunFailure[];
  /** Null when there were no runs — not a 0% failure rate. */
  run_failure_rate_pct: number | null;
  intents: number;
  /** Approved intents that never became a `trades` row at all. */
  intents_without_trade: number;
  trades: number;
  by_trade_status: StatusCount[];
  confirmed_trades: number;
  failed_trades: number;
  /** Still PENDING or SENT: neither succeeded nor failed. */
  unresolved_trades: number;
  failure_rate_pct: number | null;
  by_failure: { reason: string; count: number }[];
  failures: TradeFailure[];
  truncated: boolean;
}

export interface Trading {
  opened: number;
  closed: number;
  /** Marked closed with no closing price — valued nowhere, counted here. */
  unpriced_closes: number;
  /** False when nothing closed: no result to state, not a zero result. */
  has_data: boolean;
  wins: number;
  losses: number;
  flat: number;
  win_rate_pct: number | null;
  /** Price units × size, signed. A string, never parsed for arithmetic. */
  realized_pnl: string;
  gross_profit: string;
  /** Negative. */
  gross_loss: string;
  avg_hold_ms: number | null;
  max_hold_ms: number | null;
  by_exit: { kind: string; count: number }[];
}

/** One consilium seat's conduct over the period. */
export interface SeatBehaviour {
  seat: string;
  verdicts: number;
  vetoes: number;
  veto_pct: number | null;
  directional: number;
  abstentions: number;
  /** Argued one direction in the discussion, then did not vote for it. */
  concessions: number;
  /** Share of this seat's abstentions, not of its verdicts. */
  concession_pct: number | null;
  confidence_scored: number;
  avg_confidence: number | null;
  min_confidence: number | null;
  max_confidence: number | null;
  confidence_buckets: { label: string; count: number }[];
}

export interface Seats {
  syntheses: number;
  verdicts: number;
  /** Column order for the confidence bands, present even with no seats. */
  bucket_labels: string[];
  by_seat: SeatBehaviour[];
}

/**
 * The metrics blob as stored. Every group after the first two is optional:
 * reports collected by an earlier slice exist in the table without the groups
 * added later, and a missing group is "not collected then", not an empty one.
 */
export interface ReportMetrics {
  period_start: string;
  period_end: string;
  /** False when nothing at all happened in the window. */
  has_data: boolean;
  funnel: FunnelStage[];
  refusals: {
    by_reason: ReasonCount[];
    veto_verdicts: number;
  };
  divergence?: Divergence;
  duplicates?: Duplicates;
  cost?: Cost;
  speed?: Speed;
  reliability?: Reliability;
  trading?: Trading;
  seats?: Seats;
}

export interface Report extends ReportSummary {
  metrics: ReportMetrics;
  narrative: string | null;
}

export interface CollectReportArgs {
  report_type: ReportType;
  period_start: string;
  period_end: string;
}

const REPORTS_KEY = ["reports"] as const;

export function useReportsQuery() {
  return useQuery<ReportSummary[]>({
    queryKey: REPORTS_KEY,
    queryFn: () => apiFetch<ReportSummary[]>("/api/reports"),
    staleTime: 10_000,
  });
}

/** The full report. Disabled until a row is actually selected. */
export function useReportQuery(reportId: number | null) {
  return useQuery<Report>({
    queryKey: ["reports", reportId],
    queryFn: () => apiFetch<Report>(`/api/reports/${reportId}`),
    enabled: reportId !== null,
    staleTime: 60_000,
  });
}

export function useCollectReport() {
  const queryClient = useQueryClient();
  return useMutation<Report, Error, CollectReportArgs>({
    mutationFn: payload =>
      apiFetch<Report>("/api/reports/collect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: report => {
      // The new report is already in hand; seed its detail cache and refresh
      // the list so it appears at the top without a second round trip.
      queryClient.setQueryData(["reports", report.id], report);
      void queryClient.invalidateQueries({ queryKey: REPORTS_KEY });
    },
  });
}
