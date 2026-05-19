import { useQuery } from "@tanstack/react-query";

import type { SignalItem } from "./signals";
import { apiFetch } from "./client";

export interface EpicStats {
  epic: string;
  signals_count: number;
  intents_count: number;
  filled: number;
  closed: number;
  wins: number;
  losses: number;
  realized: string;
  execution_rate: number | null;
  win_rate: number | null;
}

export function useEpicStatsQuery(epic: string | null) {
  return useQuery<EpicStats>({
    queryKey: ["epic-stats", epic],
    queryFn: () =>
      apiFetch<EpicStats>(
        `/api/dashboard/epics/${encodeURIComponent(epic ?? "")}/stats`,
      ),
    enabled: epic !== null,
    staleTime: 10_000,
  });
}

export function useEpicSignalsQuery(epic: string | null, limit: number = 100) {
  return useQuery<SignalItem[]>({
    queryKey: ["epic-signals", epic, limit],
    queryFn: () =>
      apiFetch<SignalItem[]>(
        `/api/dashboard/epics/${encodeURIComponent(epic ?? "")}/signals?limit=${limit}`,
      ),
    enabled: epic !== null,
    staleTime: 10_000,
  });
}
