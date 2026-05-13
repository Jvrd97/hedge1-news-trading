import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface NewsItem {
  id: number;
  url: string;
  title: string;
  snippet: string;
  source: string;
  published_at: string;
  fetched_at: string;
}

export function useNewsQuery(limit = 50) {
  return useQuery<NewsItem[]>({
    queryKey: ["news", limit],
    queryFn: () => apiFetch<NewsItem[]>(`/api/news?limit=${limit}`),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
