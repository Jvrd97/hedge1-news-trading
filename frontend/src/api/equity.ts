import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface EquityPoint {
  synced_at: string;
  equity: string;
  balance: string;
  profit_loss: string;
}

export interface EquitySeries {
  currency: string | null;
  points: EquityPoint[];
  ath: string | null;
  atl: string | null;
  ath_at: string | null;
  atl_at: string | null;
  current: string | null;
}

export function useEquitySeriesQuery(days: number = 30) {
  return useQuery<EquitySeries>({
    queryKey: ["equity", days],
    queryFn: () =>
      apiFetch<EquitySeries>(`/api/dashboard/equity?days=${days}`),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
