import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface Quote {
  // Decimals arrive as strings to preserve precision.
  bid: string;
  ask: string;
  mid: string;
  fetched_at: string;
}

export interface QuotesResponse {
  quotes: Record<string, Quote>;
  errors: Record<string, string>;
}

export function useQuotesQuery(epics: string[]) {
  // Dedupe + sort so the query key is stable regardless of caller ordering.
  const key = [...new Set(epics)].sort();
  return useQuery<QuotesResponse>({
    queryKey: ["quotes", key],
    queryFn: () => {
      if (key.length === 0) return Promise.resolve({ quotes: {}, errors: {} });
      const qs = key.map((e) => `epic=${encodeURIComponent(e)}`).join("&");
      return apiFetch<QuotesResponse>(`/api/quotes?${qs}`);
    },
    enabled: key.length > 0,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
