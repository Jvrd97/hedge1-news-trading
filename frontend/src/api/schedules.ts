// [review:need-review] selfreview-01
// summary: typed client for /api/settings/schedules — list the job schedules and
// rewrite one, with the server-computed next run coming back on every response.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

/** One row of `job_schedules`. `next_run_at` is derived by the backend. */
export interface JobSchedule {
  job_name: string;
  cron_expr: string;
  timezone: string;
  enabled: boolean;
  /** ISO-8601 UTC, or null when the job has never run. */
  last_run_at: string | null;
  /** ISO-8601 UTC, or null when the job is disabled or the row is unreadable. */
  next_run_at: string | null;
}

/** The three fields an operator may change; the job name is the URL. */
export interface ScheduleUpdate {
  cron_expr: string;
  timezone: string;
  enabled: boolean;
}

export interface SaveScheduleArgs {
  jobName: string;
  update: ScheduleUpdate;
}

const SCHEDULES_KEY = ["settings", "schedules"] as const;

export function useSchedulesQuery() {
  return useQuery<JobSchedule[]>({
    queryKey: SCHEDULES_KEY,
    queryFn: () => apiFetch<JobSchedule[]>("/api/settings/schedules"),
    staleTime: 10_000,
  });
}

export function useSaveSchedule() {
  const queryClient = useQueryClient();
  return useMutation<JobSchedule, Error, SaveScheduleArgs>({
    mutationFn: ({ jobName, update }) =>
      apiFetch<JobSchedule>(`/api/settings/schedules/${encodeURIComponent(jobName)}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(update),
      }),
    onSuccess: saved => {
      // Patch the saved row in place rather than refetching: the response
      // already carries the recomputed next run.
      queryClient.setQueryData<JobSchedule[]>(SCHEDULES_KEY, current =>
        current?.map(row => (row.job_name === saved.job_name ? saved : row)),
      );
      // The dashboard countdown reads the same row through its own endpoint.
      void queryClient.invalidateQueries({ queryKey: ["schedule"] });
    },
  });
}
