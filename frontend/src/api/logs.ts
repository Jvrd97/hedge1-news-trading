import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export type LogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR" | "CRITICAL";

export interface LogEntry {
  timestamp: string;
  level: LogLevel;
  logger: string;
  message: string;
  extras: Record<string, unknown>;
}

export interface UseLogsParams {
  limit?: number;
  level?: LogLevel;
}

export function useLogsQuery({ limit = 200, level = "INFO" }: UseLogsParams = {}) {
  return useQuery<LogEntry[]>({
    queryKey: ["logs", limit, level],
    queryFn: () => apiFetch<LogEntry[]>(`/api/logs?limit=${limit}&level=${level}`),
    refetchInterval: 3_000,
    staleTime: 1_000,
  });
}
