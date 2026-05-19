import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface RunSummary {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  error: string | null;
}

export interface RunDetail {
  id: number;
  started_at: string;
  finished_at: string | null;
  status: string;
  error: string | null;
  news_count: number;
  signals_count: number;
  llm_calls_count: number;
  cost_usd_total: string;
  intents_count: number;
  filled: number;
  closed: number;
  wins: number;
  losses: number;
  realized: string;
  execution_rate: number | null;
  win_rate: number | null;
}

export function useRunsListQuery(limit: number = 50, offset: number = 0) {
  return useQuery<RunSummary[]>({
    queryKey: ["runs", limit, offset],
    queryFn: () =>
      apiFetch<RunSummary[]>(
        `/api/dashboard/runs?limit=${limit}&offset=${offset}`,
      ),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}

export function useRunDetailQuery(runId: number | null) {
  return useQuery<RunDetail>({
    queryKey: ["run", runId],
    queryFn: () => apiFetch<RunDetail>(`/api/dashboard/runs/${runId}`),
    enabled: runId !== null,
    staleTime: 10_000,
  });
}

export interface RunSynthesis {
  synthesis_id: number;
  tick_id: number;
  asset: string;
  direction: string | null;
  confidence: string | null;
  rationale: string | null;
  signal_id: number | null;
  created_at: string;
}

export function useRunSynthesesQuery(runId: number | null) {
  return useQuery<RunSynthesis[]>({
    queryKey: ["run-syntheses", runId],
    queryFn: () =>
      apiFetch<RunSynthesis[]>(`/api/dashboard/runs/${runId}/syntheses`),
    enabled: runId !== null,
    staleTime: 10_000,
  });
}
