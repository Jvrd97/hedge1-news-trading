// [review:need-review] run11-01-epic-instrument-names
// summary: Epic DTO carries broker name/asset_class
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface Epic {
  epic: string;
  tradeable: boolean;
  keyword: string | null;
  leverage: number | null;
  // Broker instrument metadata; null until the epics loader has run since
  // the name columns were added.
  name: string | null;
  asset_class: string | null;
}

export function useEpicsQuery() {
  return useQuery<Epic[]>({
    queryKey: ["epics"],
    queryFn: () => apiFetch<Epic[]>("/api/epics"),
    staleTime: 30_000,
  });
}

interface UpdateEpicInput {
  epic: string;
  tradeable?: boolean;
  keyword?: string;
  leverage?: number | null;
}

export function useUpdateEpicMutation() {
  const queryClient = useQueryClient();
  return useMutation<Epic, Error, UpdateEpicInput>({
    mutationFn: ({ epic, tradeable, keyword, leverage }) => {
      const body: Record<string, unknown> = {};
      if (tradeable !== undefined) body.tradeable = tradeable;
      if (keyword !== undefined) body.keyword = keyword;
      if (leverage !== undefined) body.leverage = leverage;
      return apiFetch<Epic>(`/api/epics/${encodeURIComponent(epic)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["epics"] });
    },
  });
}

export function useRefreshEpicsMutation() {
  const queryClient = useQueryClient();
  return useMutation<{ fetched: number }, Error>({
    mutationFn: () =>
      apiFetch<{ fetched: number }>("/api/epics/refresh", { method: "POST" }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["epics"] });
    },
  });
}

export function useSuggestKeywordsMutation() {
  return useMutation<{ keyword: string }, Error, { epic: string }>({
    mutationFn: ({ epic }) =>
      apiFetch<{ keyword: string }>(
        `/api/epics/${encodeURIComponent(epic)}/suggest-keywords`,
        { method: "POST" },
      ),
  });
}
