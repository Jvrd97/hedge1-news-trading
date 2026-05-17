import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface Candle {
  epic: string;
  ts: string;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string | null;
}

// Legacy export — the watch list now comes from `capital_com_epics` via
// `useEpicsQuery()`. Kept for older imports / unit fixtures.
export const TRACKED_EPICS = ["US500", "GOLD", "OIL_CRUDE"] as const;
export type TrackedEpic = (typeof TRACKED_EPICS)[number];

export function usePriceHistoryQuery(epic: string | null) {
  return useQuery<Candle[]>({
    queryKey: ["prices", epic],
    queryFn: () => apiFetch<Candle[]>(`/api/prices/${epic}/history`),
    // Disabled until the caller has resolved a real epic (whitelist may be
    // loading / empty on first mount).
    enabled: Boolean(epic),
    staleTime: 60_000,
  });
}

export interface BackfillResult {
  written: Record<string, number>;
}

export function useBackfillPricesMutation() {
  const queryClient = useQueryClient();
  return useMutation<BackfillResult, Error>({
    mutationFn: () =>
      apiFetch<BackfillResult>("/api/prices/backfill", { method: "POST" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["prices"] });
    },
  });
}
