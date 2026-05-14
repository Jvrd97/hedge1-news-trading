import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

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

export interface FetchNewsResult {
  fetched: number;
  total_recent: number;
}

export function useNewsQuery(limit = 50) {
  return useQuery<NewsItem[]>({
    queryKey: ["news", limit],
    queryFn: () => apiFetch<NewsItem[]>(`/api/news?limit=${limit}`),
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}

export function useFetchNewsMutation() {
  const queryClient = useQueryClient();
  return useMutation<FetchNewsResult, Error>({
    mutationFn: () =>
      apiFetch<FetchNewsResult>("/api/news/fetch", { method: "POST" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["news"] });
    },
  });
}
