import { useQuery } from "@tanstack/react-query";

import { apiFetch, ApiError } from "./client";

export interface AccountSnapshot {
  account_id: string;
  currency: string;
  balance: string;
  available: string;
  profit_loss: string;
  equity: string;
  synced_at: string;
}

export function useAccountQuery() {
  return useQuery<AccountSnapshot | null>({
    queryKey: ["account"],
    queryFn: async () => {
      try {
        return await apiFetch<AccountSnapshot>("/api/account");
      } catch (err) {
        if (err instanceof ApiError && err.status === 404) {
          return null;
        }
        throw err;
      }
    },
    refetchInterval: 30_000,
    staleTime: 10_000,
  });
}
