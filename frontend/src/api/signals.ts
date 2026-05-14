import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface RunPipelineResult {
  status: string;
}

export type PipelinePhase =
  | "idle"
  | "fetching_news"
  | "analyzing"
  | "done"
  | "failed";

export interface PipelineProgress {
  running: boolean;
  phase: PipelinePhase;
  done: number;
  total: number;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  signals_created: number;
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
  reasoning: string;
  clamped: boolean;
  created_at: string;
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
