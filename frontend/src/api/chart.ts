import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface ChartCandle {
  ts: string;
  // Decimals arrive as strings to avoid float drift.
  open: string;
  high: string;
  low: string;
  close: string;
}

export interface ChartCandlesResponse {
  asset: string;
  epic: string | null;
  resolution: string;
  bars: ChartCandle[];
}

export interface ChartMarker {
  trade_id: number;
  intent_id: number;
  signal_id: number;
  synthesis_id: number | null;
  asset: string;
  direction: "BUY" | "SELL";
  entry_ts: string;
  entry_price: string;
  sl_price: string;
  tp_price: string;
  // Original LLM-emitted estimate from `signals.entry_price_estimate`.
  // Null on pre-migration-0009 signals — chart hides the slippage indicator.
  signal_entry_price_estimate: string | null;
  exit_ts: string | null;
  exit_price: string | null;
}

export interface ChartRejectedMarker {
  synthesis_id: number;
  asset: string;
  direction: string | null;
  confidence: string | null;
  decision_ts: string;
}

export interface ChartMarkersResponse {
  asset: string;
  markers: ChartMarker[];
  rejected: ChartRejectedMarker[];
}

export interface ChartChainNews {
  id: number;
  url: string;
  title: string;
  source: string;
  published_at: string;
}

export interface PromptMessage {
  role: string;
  content: string;
}

export interface ChartChainClassification {
  id: number;
  news_id: number;
  asset: string | null;
  direction: string | null;
  confidence: string | null;
  model: string;
  raw_response: Record<string, unknown>;
  prompt_text: PromptMessage[] | null;
  created_at: string;
}

export interface ChartSynthesis {
  synthesis_id: number;
  tick_id: number;
  asset: string;
  direction: string | null;
  confidence: string | null;
  rationale: string | null;
  model: string;
  created_at: string;
  signal_id: number | null;
  take_profit_price: string | null;
  stop_loss_price: string | null;
  take_profit_pct: string | null;
  stop_loss_pct: string | null;
  entry_price_estimate: string | null;
  reasoning: string | null;
  degraded: boolean;
  degraded_reason: string | null;
  prompt_text: PromptMessage[] | null;
}

export interface ChartConsiliumTurn {
  turn_idx: number;
  agent: string;
  role: string;
  content: string;
  model: string;
  tokens_in: number | null;
  tokens_out: number | null;
  cost_usd: string;
  created_at: string;
}

export interface ChartConsiliumVerdict {
  agent: string;
  direction: string | null;
  confidence: string | null;
  rationale: string | null;
  has_veto: boolean;
}

export interface ChartTradeOutcome {
  trade_id: number;
  intent_id: number;
  status: string;
  direction: "BUY" | "SELL";
  size: string;
  entry_price: string;
  exit_ts: string | null;
  exit_price: string | null;
  pnl: string | null;
}

export interface ChartAggregatedDecision {
  direction: string | null;
  confidence: string | null;
  has_veto: boolean;
  majority_agents: string[];
}

export interface ChartDecision {
  synthesis: ChartSynthesis;
  trade: ChartTradeOutcome | null;
  news: ChartChainNews[];
  classifications: ChartChainClassification[];
  consilium_turns: ChartConsiliumTurn[];
  consilium_verdicts: ChartConsiliumVerdict[];
  aggregated_decision: ChartAggregatedDecision | null;
}

export function useChartCandlesQuery(
  asset: string,
  from: string,
  to: string,
  resolution = "MINUTE_15",
) {
  return useQuery<ChartCandlesResponse>({
    queryKey: ["chart-candles", asset, from, to, resolution],
    queryFn: () =>
      apiFetch<ChartCandlesResponse>(
        `/api/dashboard/chart/candles?asset=${encodeURIComponent(asset)}` +
          `&from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}` +
          `&resolution=${encodeURIComponent(resolution)}`,
      ),
    enabled: asset.length > 0,
    staleTime: 60_000,
  });
}

export function useChartMarkersQuery(asset: string, from: string, to: string) {
  return useQuery<ChartMarkersResponse>({
    queryKey: ["chart-markers", asset, from, to],
    queryFn: () =>
      apiFetch<ChartMarkersResponse>(
        `/api/dashboard/chart/markers?asset=${encodeURIComponent(asset)}` +
          `&from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
      ),
    enabled: asset.length > 0,
    staleTime: 30_000,
  });
}

export function useChartDecisionQuery(synthesisId: number | null) {
  return useQuery<ChartDecision>({
    queryKey: ["chart-decision", synthesisId],
    queryFn: () =>
      apiFetch<ChartDecision>(
        `/api/dashboard/chart/decision/${synthesisId}`,
      ),
    enabled: synthesisId !== null,
    staleTime: 60_000,
  });
}
