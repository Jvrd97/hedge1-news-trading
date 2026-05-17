import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface ScheduleResult {
  cron_expr: string;
  next_run: string;
  last_run_started_at: string | null;
  last_run_finished_at: string | null;
  seconds_until_next: number;
}

export function useScheduleQuery() {
  return useQuery<ScheduleResult>({
    queryKey: ["schedule"],
    queryFn: () => apiFetch<ScheduleResult>("/api/orchestrator/schedule"),
    // The backend returns wall-clock-relative `seconds_until_next`; refresh
    // every 10s so the dashboard countdown stays honest after wake-from-sleep.
    refetchInterval: 10_000,
    staleTime: 5_000,
  });
}
