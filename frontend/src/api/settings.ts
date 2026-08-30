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
