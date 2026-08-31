// [review:need-review] selfreview-05
// summary: typed client for /api/settings — consilium seats plus the model
// that writes the narrative over a report's metrics.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

/** Effort levels the Claude CLI accepts; null means "let the CLI decide". */
export const EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"] as const;

export type EffortLevel = (typeof EFFORT_LEVELS)[number];

export interface SeatSettings {
  model: string;
  effort: EffortLevel | null;
}

export interface ConsiliumSettings {
  coordinator: SeatSettings;
  analyst: SeatSettings;
  critic: SeatSettings;
}

export function useConsiliumSettingsQuery() {
  return useQuery<ConsiliumSettings>({
    queryKey: ["settings", "consilium"],
    queryFn: () => apiFetch<ConsiliumSettings>("/api/settings/consilium"),
    staleTime: 10_000,
  });
}

export function useSaveConsiliumSettings() {
  const queryClient = useQueryClient();
  return useMutation<ConsiliumSettings, Error, ConsiliumSettings>({
    mutationFn: payload =>
      apiFetch<ConsiliumSettings>("/api/settings/consilium", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "consilium"], saved);
    },
  });
}

/** Which model writes the narrative over a report's metrics. */
export interface ReportSettings {
  narrator_model: string;
}

export function useReportSettingsQuery() {
  return useQuery<ReportSettings>({
    queryKey: ["settings", "reports"],
    queryFn: () => apiFetch<ReportSettings>("/api/settings/reports"),
    staleTime: 10_000,
  });
}

export function useSaveReportSettings() {
  const queryClient = useQueryClient();
  return useMutation<ReportSettings, Error, ReportSettings>({
    mutationFn: payload =>
      apiFetch<ReportSettings>("/api/settings/reports", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "reports"], saved);
    },
  });
}
