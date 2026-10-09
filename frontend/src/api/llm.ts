// [review:need-review] claude-accounts
// summary: /api/health/llm now describes the Claude account ladder instead of an OpenAI key.
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface ClaudeAccount {
  name: string;
  kind: "token" | "config_dir" | "inherited";
  /** ISO time the account is parked until; null when it is serving calls. */
  limited_until: string | null;
}

export interface ClaudeConfig {
  filter_model: string;
  narrator_model: string;
  relevance_threshold: number;
  binary_present: boolean;
  accounts: ClaudeAccount[];
}

export interface LlmHealth {
  claude: "ready" | "limited" | "missing";
  claude_config: ClaudeConfig;
}

export function useLlmHealthQuery() {
  return useQuery<LlmHealth>({
    queryKey: ["health-llm"],
    queryFn: () => apiFetch<LlmHealth>("/api/health/llm"),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}

export type LlmPeriod = "24h" | "7d" | "30d" | "all";

export interface LlmCallItem {
  id: number;
  news_id: number;
  news_title: string;
  news_url: string;
  model: string;
  decision: string;
  // Decimal-as-string to avoid float drift; null on GPT rows.
  qwen_confidence: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  cost_usd: string;
  // Literal model output: Qwen {relevant, confidence} or the GPT signal JSON.
  raw_response: Record<string, unknown> | null;
  // Verbatim [{role, content}, ...] messages submitted to the model. Null on
  // legacy rows written before prompt_text persistence landed.
  prompt_text: PromptMessage[] | null;
  created_at: string;
}

export interface PromptMessage {
  role: string;
  content: string;
}

export interface LlmPeriodStats {
  total_calls: number;
  decision_counts: Record<string, number>;
  qwen_confidence_min: number | null;
  qwen_confidence_avg: number | null;
  qwen_confidence_max: number | null;
  borderline_count: number;
  // Decimal money as a string — see the backend DTO.
  spent_today_usd: string;
  daily_budget_usd: string;
}

// Poll faster while a pipeline run is in flight so the tab fills in live.
const POLL_ACTIVE_MS = 3_000;
const POLL_IDLE_MS = 15_000;

export function useLlmCallsQuery(
  period: LlmPeriod,
  limit: number,
  runActive = false,
) {
  return useQuery<LlmCallItem[]>({
    queryKey: ["llm-calls", period, limit],
    queryFn: () =>
      apiFetch<LlmCallItem[]>(
        `/api/llm/calls?period=${period}&limit=${limit}&offset=0`,
      ),
    refetchInterval: runActive ? POLL_ACTIVE_MS : POLL_IDLE_MS,
    staleTime: 2_000,
  });
}

export function useLlmStatsQuery(period: LlmPeriod, runActive = false) {
  return useQuery<LlmPeriodStats>({
    queryKey: ["llm-stats", period],
    queryFn: () =>
      apiFetch<LlmPeriodStats>(`/api/llm/stats?period=${period}`),
    refetchInterval: runActive ? POLL_ACTIVE_MS : POLL_IDLE_MS,
    staleTime: 2_000,
  });
}
