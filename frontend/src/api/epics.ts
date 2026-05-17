import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export interface Epic {
  epic: string;
  tradeable: boolean;
}

export function useEpicsQuery() {
  return useQuery<Epic[]>({
    queryKey: ["epics"],
    queryFn: () => apiFetch<Epic[]>("/api/epics"),
    staleTime: 30_000,
  });
}

interface SetTradeableInput {
  epic: string;
  tradeable: boolean;
}

export function useSetEpicTradeableMutation() {
  const queryClient = useQueryClient();
  return useMutation<Epic, Error, SetTradeableInput>({
    mutationFn: ({ epic, tradeable }) =>
      apiFetch<Epic>(`/api/epics/${encodeURIComponent(epic)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tradeable }),
      }),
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
