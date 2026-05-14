import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface RunPipelineResult {
  status: string;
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
      void queryClient.invalidateQueries({ queryKey: ["signals"] });
      void queryClient.invalidateQueries({ queryKey: ["news"] });
    },
  });
}
