import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export type TradeStatus = "PENDING" | "SENT" | "CONFIRMED" | "FAILED";

export interface Trade {
  id: number;
  intent_id: number;
  asset: string;
  direction: "BUY" | "SELL";
  // Decimals arrive as strings to avoid float drift.
  size: string;
  entry_price_estimate: string;
  take_profit_price: string;
  stop_loss_price: string;
  status: TradeStatus;
  broker_deal_reference: string | null;
  broker_order_id: string | null;
  failure_reason: string | null;
  closed_at: string | null;
  closed_price: string | null;
  created_at: string;
}

export function useTradesQuery(limit = 50) {
  return useQuery<Trade[]>({
    queryKey: ["trades", limit],
    queryFn: () => apiFetch<Trade[]>(`/api/trades?limit=${limit}`),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
