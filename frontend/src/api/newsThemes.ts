// [review:need-review] news-themes
// summary: react-query hooks over /api/news/themes (list, create, replace, delete)
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export type DirectionHint = "BUY" | "SELL";

export interface NewsTheme {
  id: number;
  name: string;
  description: string;
  // Comma-separated Currents queries; one request per term.
  search_terms: string;
  // Basket of epics the theme moves; cut to the tradeable set at run time.
  epics: string[];
  direction_hint: DirectionHint | null;
  enabled: boolean;
}

export type NewsThemeInput = Omit<NewsTheme, "id">;

const THEMES_KEY = ["news-themes"] as const;
const THEMES_STALE_MS = 30_000;

export function useNewsThemesQuery() {
  return useQuery<NewsTheme[]>({
    queryKey: THEMES_KEY,
    queryFn: () => apiFetch<NewsTheme[]>("/api/news/themes"),
    staleTime: THEMES_STALE_MS,
  });
}

function jsonInit(method: string, body: NewsThemeInput): RequestInit {
  return {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
}

export function useSaveNewsThemeMutation() {
  const queryClient = useQueryClient();
  return useMutation<NewsTheme, Error, { id: number | null; theme: NewsThemeInput }>({
    mutationFn: ({ id, theme }) =>
      id === null
        ? apiFetch<NewsTheme>("/api/news/themes", jsonInit("POST", theme))
        : apiFetch<NewsTheme>(`/api/news/themes/${id}`, jsonInit("PUT", theme)),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: THEMES_KEY });
    },
  });
}

export function useDeleteNewsThemeMutation() {
  const queryClient = useQueryClient();
  return useMutation<{ id: number }, Error, { id: number }>({
    mutationFn: ({ id }) =>
      apiFetch<{ id: number }>(`/api/news/themes/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: THEMES_KEY });
    },
  });
}
