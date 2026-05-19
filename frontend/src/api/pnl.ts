import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export type PnlGrain = "month" | "year";

export interface PnlBucket {
  bucket_start: string;
  realized: string;
  wins: number;
  losses: number;
  closed: number;
}

export interface PnlSeries {
  grain: PnlGrain;
  buckets: PnlBucket[];
  total_realized: string;
  total_wins: number;
  total_losses: number;
  total_closed: number;
}

export function usePnlSeriesQuery(grain: PnlGrain = "month") {
  return useQuery<PnlSeries>({
    queryKey: ["pnl", grain],
    queryFn: () =>
      apiFetch<PnlSeries>(`/api/dashboard/pnl?grain=${grain}`),
    refetchInterval: 60_000,
    staleTime: 30_000,
  });
}
