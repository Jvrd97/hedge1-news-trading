// [review:need-review] reports-copy-01
// summary: unit — the copied text keeps every section, never turns a missing
// measurement into a zero, and survives a pipe inside a headline.
/**
 * Unit: `reportToMarkdown`.
 *
 * Boundary: a pure function over the metrics blob. No rendering, no clipboard —
 * the button is a one-line call, and everything worth locking down is here.
 *
 * What these lock down:
 *   * every section heading is present, in the order the page shows them
 *   * a group the report was collected without says so, rather than vanishing
 *     or reading as an empty period
 *   * a null measurement stays an em dash and never becomes 0
 *   * a pipe in free text does not break the table it sits in
 *   * "nothing closed" is stated as no data, not as a zero result
 */

import { describe, expect, test } from "bun:test";

import type { Report, ReportMetrics } from "@/api/reports";

import { reportToMarkdown } from "./toMarkdown";

const SECTION_TITLES = [
  "## Narrative",
  "## Loss funnel",
  "## Decision reasons",
  "## Stage divergence",
  "## Duplicate stories",
  "## Money",
  "## Speed",
  "## Reliability",
  "## Trading result",
  "## Consilium seats",
];

function metrics(overrides: Partial<ReportMetrics> = {}): ReportMetrics {
  return {
    period_start: "2026-09-01T00:00:00+00:00",
    period_end: "2026-09-02T00:00:00+00:00",
    has_data: true,
    funnel: [
      { stage: "news", count: 628, kept_pct: null },
      { stage: "signals", count: 0, kept_pct: 0 },
    ],
    refusals: {
      by_reason: [{ reason: "no_votes", count: 20 }],
      veto_verdicts: 0,
    },
    ...overrides,
  };
}

function report(overrides: Partial<Report> = {}): Report {
  return {
    id: 3,
    report_type: "daily",
    period_start: "2026-09-01T00:00:00+00:00",
    period_end: "2026-09-02T00:00:00+00:00",
    has_narrative: true,
    cost_usd: "0.136742",
    created_at: "2026-09-01T09:46:23+00:00",
    narrative: "The period was not empty.",
    metrics: metrics(),
    ...overrides,
  };
}

describe("reportToMarkdown", () => {
  test("carries every section, in the order the page shows them", () => {
    const text = reportToMarkdown(report());

    let cursor = -1;
    for (const title of SECTION_TITLES) {
      const found = text.indexOf(title);
      expect(found).toBeGreaterThan(cursor);
      cursor = found;
    }
  });

  test("names the report and its period in the heading", () => {
    const text = reportToMarkdown(report());

    expect(text).toContain("# Report #3");
    expect(text).toContain("daily");
  });

  test("says a group was not collected rather than dropping its heading", () => {
    const text = reportToMarkdown(report());

    // The fixture carries only funnel and refusals; the other seven are absent.
    expect(text).toContain("## Money");
    expect(text).toContain("Not collected");
  });

  test("renders the human label, not the backend key", () => {
    const text = reportToMarkdown(report());

    expect(text).toContain("News ingested");
    expect(text).toContain("Every seat abstained");
    expect(text).not.toContain("| news |");
    expect(text).not.toContain("| no_votes |");
  });

  test("a missing measurement stays an em dash and never becomes a zero", () => {
    const text = reportToMarkdown(report());

    // `news` has no previous stage, so its kept_pct is null — "—", not "0.0%".
    const newsRow = text
      .split("\n")
      .find(line => line.includes("News ingested"));
    expect(newsRow).toBeDefined();
    expect(newsRow).toContain("—");
    expect(newsRow).not.toContain("0.0%");
  });

  test("a real zero is still printed as a zero", () => {
    const text = reportToMarkdown(report());

    const signalsRow = text
      .split("\n")
      .find(line => line.includes("Signals emitted"));
    expect(signalsRow).toContain("0.0%");
  });

  test("a pipe in free text does not break its table", () => {
    const text = reportToMarkdown(
      report({
        metrics: metrics({
          duplicates: {
            window_minutes: 30,
            news: 2,
            stories: 1,
            duplicates: 1,
            duplicate_pct: 50,
            truncated: false,
            clusters: [
              {
                source: "example.com",
                asset: "GOLD",
                size: 2,
                first_published_at: "2026-09-01T08:00:00+00:00",
                last_published_at: "2026-09-01T08:10:00+00:00",
                sample_title: "Gold up | Fed holds",
              },
            ],
          },
        }),
      }),
    );

    const row = text.split("\n").find(line => line.includes("Gold up"));
    expect(row).toContain("Gold up \\| Fed holds");
    // Escaped, so the row still has exactly the five declared columns.
    expect(row?.replace(/\\\|/g, "").split("|").length).toBe(7);
  });

  test("nothing closed is stated as no data, not as a zero result", () => {
    const text = reportToMarkdown(
      report({
        metrics: metrics({
          trading: {
            opened: 0,
            closed: 0,
            unpriced_closes: 0,
            has_data: false,
            wins: 0,
            losses: 0,
            flat: 0,
            win_rate_pct: null,
            realized_pnl: "0",
            gross_profit: "0",
            gross_loss: "0",
            avg_hold_ms: null,
            max_hold_ms: null,
            by_exit: [],
          },
        }),
      }),
    );

    expect(text).toContain("not one position closed");
    expect(text).not.toContain("0.0% win rate");
  });

  test("an empty window says so instead of reading as a quiet period", () => {
    const text = reportToMarkdown(
      report({ metrics: metrics({ has_data: false }) }),
    );

    expect(text).toContain("Nothing ran in this window");
  });

  test("a report with no narrative says so", () => {
    const text = reportToMarkdown(report({ narrative: null }));

    expect(text).toContain("No narrative was written");
  });
});
