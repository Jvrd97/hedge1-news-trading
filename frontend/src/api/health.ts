import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface HealthStatus {
  status: string;
  db: string;
}

export function useHealthQuery() {
  return useQuery<HealthStatus>({
    queryKey: ["health"],
    queryFn: () => apiFetch<HealthStatus>("/api/health"),
    refetchInterval: 30_000,
    staleTime: 5_000,
  });
}
