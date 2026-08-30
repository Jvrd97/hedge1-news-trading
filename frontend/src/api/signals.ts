import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface RunPipelineResult {
  status: string;
}

export type PipelinePhase =
  | "idle"
  | "fetching_news"
  | "analyzing"
  | "synthesizing"
  | "done"
  | "failed";

export type SynthStatus =
  | "pending"
  | "executed"
  | "skipped_active"
  | "skipped_other"
  // The consilium deliberated and decided to stand aside: no signal, but the
  // asset still appears in the synth footer.
  | "no_trade";

export interface PipelineSynthSignal {
  asset: string;
  // null on a NONE verdict — the consilium ran but chose not to trade.
  direction: "BUY" | "SELL" | null;
  confidence: number | null;
  signal_id: number | null;
  status: SynthStatus;
  // Drill-down fields (null until the orchestrator finishes the synth call).
  rationale?: string | null;
  entry_price?: number | null;
  take_profit_price?: number | null;
  stop_loss_price?: number | null;
  news_pack?: PipelineSynthNewsRef[];
  weighted_vote?: string | null;
  rsi?: number | null;
  sma?: number | null;
}

export interface PipelineFeedItem {
  news_id: number;
  title: string;
  snippet: string;
  // null while the item is in flight, then a signal verdict ("BUY 0.80") or a
  // rejection label ("irrelevant" / "error").
  result: string | null;
  // Stage-1 classifier's pick: US500 | GOLD | OIL_CRUDE | null.
  asset: string | null;
  // Drill-down fields (null when the stage didn't run for this item).
  filter_decision?: string | null;
  filter_model?: string | null;
  filter_confidence?: number | null;
  classifier_direction?: string | null;
  classifier_confidence?: number | null;
}

export interface PipelineSynthNewsRef {
  news_id: number;
  title: string;
  direction: string;
  confidence: number;
}

export interface PipelineCounters {
  started: number;
  completed: number;
  failed: number;
  in_flight: number;
}

// Live consilium transcript (consilium-07): one chat turn streamed during an
// active tick. `content` is trimmed server-side to a preview length.
export interface PipelineConsiliumTurn {
  asset: string;
  turn_idx: number;
  agent: string;
  role: string;
  content: string;
  model: string;
}

// One agent's final verdict streamed live during the vote round. `has_veto`
// is the moderator's view at stream time; the persisted DecisionSidePanel
// carries the authoritative flag once the run finishes.
export interface PipelineConsiliumVerdict {
  asset: string;
  agent: string;
  direction: string | null;
  confidence: number | null;
  has_veto: boolean;
}

export interface PipelineProgress {
  running: boolean;
  phase: PipelinePhase;
  done: number;
  total: number;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  signals_created: number;
  // Optional: present only once the live-feed backend DTO is deployed.
  // `current` is always null under the parallel wave (slice 2 of
  // analysis-async-parallelization) — the `wave1` counters replaced it.
  current?: PipelineFeedItem | null;
  feed?: PipelineFeedItem[];
  // Stage-2 synthesizer verdicts for the current tick (BUY/SELL only).
  synth_signals?: PipelineSynthSignal[];
  // Stepper UI: per-phase ISO start timestamp and final duration in seconds.
  phase_started_at?: Partial<Record<PipelinePhase, string>>;
  phase_durations?: Partial<Record<PipelinePhase, number>>;
  // Live tradeable-epics set for the current tick (source of truth: backend
  // `capital_com_epics.tradeable=true`). UI renders one column per entry.
  classifier_assets?: string[];
  // Parallel-wave-1 (filter+classify) counters — populated while
  // `phase === "analyzing"`. Replaces per-item `current` slot.
  wave1?: PipelineCounters;
  // Parallel-wave-2 (synthesizer) in-flight asset names — populated while
  // `phase === "synthesizing"`. Sorted by the backend for stable rendering.
  wave2_in_flight?: string[];
  // Live consilium transcript (consilium-07): bounded, oldest-first streams of
  // chat turns and final verdicts, populated while `phase === "synthesizing"`.
  consilium_turns?: PipelineConsiliumTurn[];
  consilium_verdicts?: PipelineConsiliumVerdict[];
}

export interface SignalItem {
  id: number;
  news_id: number;
  news_title: string;
  news_url: string;
  asset: string;
  direction: "BUY" | "SELL" | "NONE";
  confidence: number;
  entry_offset_pct: number;
  take_profit_pct: number;
  stop_loss_pct: number;
  // Absolute prices the LLM emits from the quote (ADR-0023). Decimals arrive as
  // strings to avoid float drift; null for signals created before migration 0009.
  entry_price_estimate: string | null;
  take_profit_price: string | null;
  stop_loss_price: string | null;
  quote_fetched_at: string | null;
  reasoning: string;
  clamped: boolean;
  processed_at: string | null;
  created_at: string;
  // Chart deep-link context — null on legacy signals without a synthesis row.
  run_id: number | null;
  synthesis_id: number | null;
}

export function useSignalsQuery(limit = 50) {
  return useQuery<SignalItem[]>({
    queryKey: ["signals", limit],
    queryFn: () => apiFetch<SignalItem[]>(`/api/signals?limit=${limit}`),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}

export function useRunPipelineMutation() {
  const queryClient = useQueryClient();
  return useMutation<RunPipelineResult, Error>({
    mutationFn: () =>
      apiFetch<RunPipelineResult>("/api/orchestrator/run-hourly-chain", {
        method: "POST",
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["pipeline-progress"] });
    },
  });
}

export function usePipelineProgressQuery() {
  return useQuery<PipelineProgress>({
    queryKey: ["pipeline-progress"],
    queryFn: () => apiFetch<PipelineProgress>("/api/orchestrator/progress"),
    // Poll fast while a run is in flight, idle otherwise.
    refetchInterval: (query) =>
      query.state.data?.running ? 2_000 : false,
    staleTime: 0,
  });
}
