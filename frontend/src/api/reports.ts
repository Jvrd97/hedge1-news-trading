// [review:need-review] selfreview-02
// summary: typed client for /api/reports — list the stored reports, open one,
// and collect one by hand over an explicit window.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

/** Period shapes the backend knows how to collect. */
export type ReportType = "daily" | "weekly";

/** One row of the reports list. The metrics blob is not carried here. */
export interface ReportSummary {
  id: number;
  report_type: ReportType;
  /** ISO-8601 with offset. The period is half-open: `[start, end)`. */
  period_start: string;
  period_end: string;
  has_narrative: boolean;
  /** Decimal serialised as a string — never parse it for arithmetic. */
  cost_usd: string;
  created_at: string;
}

/** One funnel stage. `kept_pct` is the share of the previous stage. */
export interface FunnelStage {
  stage: string;
  count: number;
  kept_pct: number | null;
}

export interface ReasonCount {
  reason: string;
  count: number;
}

export interface ReportMetrics {
  period_start: string;
  period_end: string;
  /** False when nothing at all happened in the window. */
  has_data: boolean;
  funnel: FunnelStage[];
  refusals: {
    by_reason: ReasonCount[];
    veto_verdicts: number;
  };
}

export interface Report extends ReportSummary {
  metrics: ReportMetrics;
  narrative: string | null;
}

export interface CollectReportArgs {
  report_type: ReportType;
  period_start: string;
  period_end: string;
}

const REPORTS_KEY = ["reports"] as const;

export function useReportsQuery() {
  return useQuery<ReportSummary[]>({
    queryKey: REPORTS_KEY,
    queryFn: () => apiFetch<ReportSummary[]>("/api/reports"),
    staleTime: 10_000,
  });
}

/** The full report. Disabled until a row is actually selected. */
export function useReportQuery(reportId: number | null) {
  return useQuery<Report>({
    queryKey: ["reports", reportId],
    queryFn: () => apiFetch<Report>(`/api/reports/${reportId}`),
    enabled: reportId !== null,
    staleTime: 60_000,
  });
}

export function useCollectReport() {
  const queryClient = useQueryClient();
  return useMutation<Report, Error, CollectReportArgs>({
    mutationFn: payload =>
      apiFetch<Report>("/api/reports/collect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }),
    onSuccess: report => {
      // The new report is already in hand; seed its detail cache and refresh
      // the list so it appears at the top without a second round trip.
      queryClient.setQueryData(["reports", report.id], report);
      void queryClient.invalidateQueries({ queryKey: REPORTS_KEY });
    },
  });
}
