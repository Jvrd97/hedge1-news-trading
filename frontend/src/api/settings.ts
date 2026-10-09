// [review:need-review] apikeys-01
// summary: typed client for /api/settings — provider credentials, consilium
// seats, and the model that writes the narrative over a report's metrics.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

/** Effort levels the Claude CLI accepts; null means "let the CLI decide". */
export const EFFORT_LEVELS = ["low", "medium", "high", "xhigh", "max"] as const;

export type EffortLevel = (typeof EFFORT_LEVELS)[number];

export interface SeatSettings {
  model: string;
  effort: EffortLevel | null;
}

export interface ConsiliumSettings {
  coordinator: SeatSettings;
  analyst: SeatSettings;
  critic: SeatSettings;
  optimist: SeatSettings;
}

export function useConsiliumSettingsQuery() {
  return useQuery<ConsiliumSettings>({
    queryKey: ["settings", "consilium"],
    queryFn: () => apiFetch<ConsiliumSettings>("/api/settings/consilium"),
    staleTime: 10_000,
  });
}

export function useSaveConsiliumSettings() {
  const queryClient = useQueryClient();
  return useMutation<ConsiliumSettings, Error, ConsiliumSettings>({
    mutationFn: payload =>
      apiFetch<ConsiliumSettings>("/api/settings/consilium", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "consilium"], saved);
    },
  });
}

/** Which model writes the narrative over a report's metrics. */
export interface ReportSettings {
  narrator_model: string;
}

export function useReportSettingsQuery() {
  return useQuery<ReportSettings>({
    queryKey: ["settings", "reports"],
    queryFn: () => apiFetch<ReportSettings>("/api/settings/reports"),
    staleTime: 10_000,
  });
}

export function useSaveReportSettings() {
  const queryClient = useQueryClient();
  return useMutation<ReportSettings, Error, ReportSettings>({
    mutationFn: payload =>
      apiFetch<ReportSettings>("/api/settings/reports", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "reports"], saved);
    },
  });
}

/** The three provider credentials, as the settings page is allowed to see them.
 * LLM access is the Claude account ladder (CLAUDE_OAUTH_TOKENS in .env), not a key here. */
export const CREDENTIAL_NAMES = [
  "capital_com_api_key",
  "capital_com_password",
  "current_api_key",
] as const;

export type CredentialName = (typeof CREDENTIAL_NAMES)[number];

/** Where the value the system actually uses came from. */
export type CredentialSource = "database" | "env" | "unset";

export interface Credential {
  name: CredentialName;
  is_set: boolean;
  /** A tail, never a value: `…4f2c`, or "" when nothing is set. */
  mask: string;
  source: CredentialSource;
}

export interface CredentialsPanel {
  /** Without it the backend can neither store a new key nor read a stored one. */
  master_key_configured: boolean;
  credentials: Credential[];
}

/**
 * What the form posts. `values` carries only the fields actually retyped — a
 * blank one is ignored rather than treated as an erasure — and `clear` is the
 * separate, explicit erasure.
 */
export interface CredentialsWrite {
  values?: Partial<Record<CredentialName, string>>;
  clear?: CredentialName[];
}

export type VerificationVerdict = "valid" | "invalid" | "unknown";

export interface Verification {
  name: CredentialName;
  verdict: VerificationVerdict;
  detail: string;
}

export function useCredentialsQuery() {
  return useQuery<CredentialsPanel>({
    queryKey: ["settings", "credentials"],
    queryFn: () => apiFetch<CredentialsPanel>("/api/settings/credentials"),
    staleTime: 10_000,
    // The panel is 403 on a deployment with the gate off. That is an answer,
    // not an outage, so there is nothing to gain from retrying it.
    retry: false,
  });
}

export function useSaveCredentials() {
  const queryClient = useQueryClient();
  return useMutation<CredentialsPanel, Error, CredentialsWrite>({
    mutationFn: payload =>
      apiFetch<CredentialsPanel>("/api/settings/credentials", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "credentials"], saved);
    },
  });
}

export function useVerifyCredential() {
  return useMutation<Verification, Error, CredentialName>({
    mutationFn: name =>
      apiFetch<Verification>(`/api/settings/credentials/${name}/verify`, {
        method: "POST",
      }),
  });
}

/** Share of equity one trade may commit, as a fraction: 0.02 is 2%. */
export interface RiskSettings {
  position_pct: string;
}

/** Same ceiling the backend enforces; the field refuses anything above it. */
export const MAX_POSITION_PCT = 25;

export function useRiskSettingsQuery() {
  return useQuery<RiskSettings>({
    queryKey: ["settings", "risk"],
    queryFn: () => apiFetch<RiskSettings>("/api/settings/risk"),
    staleTime: 10_000,
  });
}

export function useSaveRiskSettings() {
  const queryClient = useQueryClient();
  return useMutation<RiskSettings, Error, RiskSettings>({
    mutationFn: payload =>
      apiFetch<RiskSettings>("/api/settings/risk", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: saved => {
      queryClient.setQueryData(["settings", "risk"], saved);
    },
  });
}
