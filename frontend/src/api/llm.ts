import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface LlmHealth {
  ollama: "ok" | "down" | "model_missing";
  qwen_model: string | null;
  openai: "configured" | "missing";
}

export function useLlmHealthQuery() {
  return useQuery<LlmHealth>({
    queryKey: ["health-llm"],
    queryFn: () => apiFetch<LlmHealth>("/api/health/llm"),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
