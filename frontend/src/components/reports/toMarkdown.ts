// [review:need-review] reports-copy-01
// summary: one report rendered as Markdown — the same sections, labels and
// formatters the page uses, in a form that survives a paste into an issue.
import type {
  Cost,
  Divergence,
  Duplicates,
  FunnelStage,
  ReasonCount,
  Reliability,
  Report,
  Seats,
  Speed,
  Trading,
} from "@/api/reports";

import {
  formatDuration,
  formatMoment,
  formatMoney,
  formatMs,
  formatPct,
  formatSignedMoney,
} from "./format";
import {
  COST_STAGE_LABELS,
  DIVERGENCE_LABELS,
  EXIT_LABELS,
  labelFor,
  LATENCY_STAGE_LABELS,
  REASON_LABELS,
  RUN_STATUS_LABELS,
  STAGE_LABELS,
  TRADE_STATUS_LABELS,
} from "./labels";

/**
 * A report as Markdown.
 *
 * Built from the same metrics the tables render, through the same formatters
 * and the same label maps — so a figure that reads "—" on screen reads "—"
 * here, and never silently becomes a zero on the way out.
 *
 * A metric group the report was collected without is written as "not
 * collected", exactly as the page renders it. Dropping the heading instead
 * would make an old report look like a period in which nothing happened.
 *
 * Section order follows the page: the narrative first, then the pipeline in
 * the order it runs, then the three groups that judge the result.
 */

/** What the page shows for a metric group that predates its collection. */
const NOT_COLLECTED = "_Not collected — this report predates the metric._";

/** A pipe inside a cell would end the column early. */
function escapeCell(value: string): string {
  return value.replace(/\|/g, "\\|");
}

function table(headers: string[], rows: string[][]): string {
  const head = `| ${headers.join(" | ")} |`;
  const rule = `| ${headers.map(() => "---").join(" | ")} |`;
  const body = rows.map(row => `| ${row.map(escapeCell).join(" | ")} |`);
  return [head, rule, ...body].join("\n");
}

function section(title: string, body: string): string {
  return `## ${title}\n\n${body}`;
}

function funnelSection(funnel: FunnelStage[]): string {
  return table(
    ["Stage", "Count", "Kept from previous"],
    funnel.map(stage => [
      labelFor(STAGE_LABELS, stage.stage),
      String(stage.count),
      formatPct(stage.kept_pct),
    ]),
  );
}

function refusalsSection(byReason: ReasonCount[], vetoVerdicts: number): string {
  const rows = byReason.map(row => [
    labelFor(REASON_LABELS, row.reason),
    String(row.count),
  ]);
  return `${table(["Reason", "Count"], rows)}\n\nSeats that raised a veto: ${vetoVerdicts}`;
}

/** One stage-1 direction tally, rendered as "BUY×2, SELL×1". */
function formatStage1(stage1: { direction: string; count: number }[]): string {
  return stage1.length === 0
    ? "—"
    : stage1.map(d => `${d.direction}×${d.count}`).join(", ");
}

function divergenceSection(divergence: Divergence): string {
  const kinds = divergence.by_kind
    .map(row => `${labelFor(DIVERGENCE_LABELS, row.kind)}: ${row.count}`)
    .join(" · ");
  const summary = [
    `${divergence.compared} syntheses compared`,
    `${divergence.agreed} agreed`,
    kinds,
  ]
    .filter(Boolean)
    .join(" · ");
  const rows = divergence.cases.map(row => [
    row.asset,
    `#${row.run_id}`,
    formatStage1(row.stage1),
    row.stage2,
    labelFor(DIVERGENCE_LABELS, row.kind),
  ]);
  const body = table(
    ["Asset", "Run", "Stage 1", "Stage 2", "Divergence"],
    rows,
  );
  const note = divergence.truncated
    ? "\n\n_The case list was cut; the counters above are complete._"
    : "";
  return `${summary}\n\n${body}${note}`;
}

function duplicatesSection(duplicates: Duplicates): string {
  const summary = [
    `${duplicates.news} articles`,
    `${duplicates.stories} distinguishable stories`,
    `${duplicates.duplicates} retellings (${formatPct(duplicates.duplicate_pct)})`,
    `same source and asset within ${duplicates.window_minutes} min`,
  ].join(" · ");
  const rows = duplicates.clusters.map(cluster => [
    cluster.source,
    cluster.asset,
    String(cluster.size),
    formatMoment(cluster.first_published_at),
    cluster.sample_title,
  ]);
  const body = table(
    ["Source", "Asset", "Articles", "First published", "Sample headline"],
    rows,
  );
  const note = duplicates.truncated
    ? "\n\n_The cluster list was cut; the counters above are complete._"
    : "";
  return `${summary}\n\n${body}${note}`;
}

function costSection(cost: Cost): string {
  const summary = [
    `${formatMoney(cost.total_usd)} over ${cost.calls} calls`,
    `${formatMoney(cost.per_run_usd)} per run`,
    `${formatMoney(cost.per_signal_usd)} per signal`,
    `${formatMoney(cost.per_trade_usd)} per executed trade`,
  ].join(" · ");
  const stages = table(
    ["Stage", "Calls", "Spend"],
    cost.by_stage.map(bucket => [
      labelFor(COST_STAGE_LABELS, bucket.key),
      String(bucket.calls),
      formatMoney(bucket.cost_usd),
    ]),
  );
  const models = table(
    ["Model", "Calls", "Spend"],
    cost.by_model.map(bucket => [
      bucket.key,
      String(bucket.calls),
      formatMoney(bucket.cost_usd),
    ]),
  );
  return `${summary}\n\n${stages}\n\n${models}`;
}

function speedSection(speed: Speed): string {
  const summary = [
    `${speed.runs} runs`,
    `${speed.finished_runs} finished`,
    `${speed.unfinished_runs} still in flight`,
    `${formatMs(speed.avg_run_ms)} average`,
    `${formatMs(speed.max_run_ms)} worst`,
  ].join(" · ");
  const stages = table(
    ["Stage", "Calls", "Average", "Worst"],
    speed.by_stage.map(stage => [
      labelFor(LATENCY_STAGE_LABELS, stage.stage),
      String(stage.calls),
      formatMs(stage.avg_ms),
      formatMs(stage.max_ms),
    ]),
  );
  const slowest = table(
    ["Slowest call", "Subject", "Model", "Took"],
    speed.slowest_calls.map(call => [
      labelFor(LATENCY_STAGE_LABELS, call.stage),
      call.run_id === null
        ? (call.asset ?? "—")
        : `${call.asset ?? "—"} · run #${call.run_id}`,
      call.model,
      formatMs(call.latency_ms),
    ]),
  );
  return `${summary}\n\n${stages}\n\n${slowest}`;
}

function reliabilitySection(reliability: Reliability): string {
  const summary = [
    `${reliability.runs} runs (${formatPct(reliability.run_failure_rate_pct)} failed)`,
    `${reliability.intents} intents`,
    `${reliability.trades} execution attempts (${formatPct(reliability.failure_rate_pct)} refused)`,
    `${reliability.unresolved_trades} unresolved`,
    `${reliability.intents_without_trade} never sent`,
  ].join(" · ");
  const runs = table(
    ["Run outcome", "Count"],
    reliability.by_status.map(row => [
      labelFor(RUN_STATUS_LABELS, row.status),
      String(row.count),
    ]),
  );
  const trades = table(
    ["Execution outcome", "Count"],
    reliability.by_trade_status.map(row => [
      labelFor(TRADE_STATUS_LABELS, row.status),
      String(row.count),
    ]),
  );
  const refusals =
    reliability.by_failure.length === 0
      ? "No execution was refused in this period."
      : table(
          ["Refusal reason", "Count"],
          reliability.by_failure.map(row => [row.reason, String(row.count)]),
        );
  return `${summary}\n\n${runs}\n\n${trades}\n\n${refusals}`;
}

function tradingSection(trading: Trading): string {
  if (!trading.has_data) {
    return `No data: not one position closed in this period, so there is no result to report. ${trading.opened} were opened.`;
  }
  const summary = [
    `${trading.opened} opened`,
    `${trading.closed} closed`,
    `${trading.wins} won`,
    `${trading.losses} lost`,
    `${formatPct(trading.win_rate_pct)} win rate`,
  ].join(" · ");
  const result = table(
    ["Measure", "Value"],
    [
      ["Realized P&L", formatSignedMoney(trading.realized_pnl)],
      ["Gross profit", formatSignedMoney(trading.gross_profit)],
      ["Gross loss", formatSignedMoney(trading.gross_loss)],
      ["Average hold", formatDuration(trading.avg_hold_ms)],
      ["Longest hold", formatDuration(trading.max_hold_ms)],
      ["Closed with no price", String(trading.unpriced_closes)],
    ],
  );
  const exits = table(
    ["Exit", "Count"],
    trading.by_exit.map(row => [
      labelFor(EXIT_LABELS, row.kind),
      String(row.count),
    ]),
  );
  return `${summary}\n\n${result}\n\n${exits}`;
}

function seatsSection(seats: Seats): string {
  const summary = `${seats.verdicts} verdicts across ${seats.syntheses} syntheses`;
  const behaviour = table(
    [
      "Seat",
      "Verdicts",
      "Vetoes",
      "Voted a direction",
      "Abstained",
      "Conceded",
      "Confidence",
    ],
    seats.by_seat.map(seat => [
      seat.seat,
      String(seat.verdicts),
      `${seat.vetoes} (${formatPct(seat.veto_pct)})`,
      String(seat.directional),
      String(seat.abstentions),
      `${seat.concessions} (${formatPct(seat.concession_pct)})`,
      seat.avg_confidence === null
        ? "—"
        : `${Math.round(seat.avg_confidence * 100)}%`,
    ]),
  );
  const buckets = table(
    ["Confidence band", ...seats.by_seat.map(seat => seat.seat)],
    seats.bucket_labels.map((label, index) => [
      label,
      ...seats.by_seat.map(seat =>
        String(seat.confidence_buckets[index]?.count ?? 0),
      ),
    ]),
  );
  return `${summary}\n\n${behaviour}\n\n${buckets}`;
}

export function reportToMarkdown(report: Report): string {
  const metrics = report.metrics;
  const parts: string[] = [
    `# Report #${report.id}`,
    `${report.report_type} · ${formatMoment(report.period_start)} → ${formatMoment(report.period_end)} · collected ${formatMoment(report.created_at)}`,
  ];

  if (!metrics.has_data) {
    parts.push(
      "Nothing ran in this window — every counter below is zero. That is an answer, not a failure.",
    );
  }

  parts.push(
    section("Narrative", report.narrative ?? "_No narrative was written._"),
    section("Loss funnel", funnelSection(metrics.funnel)),
    section(
      "Decision reasons",
      refusalsSection(metrics.refusals.by_reason, metrics.refusals.veto_verdicts),
    ),
    section(
      "Stage divergence",
      metrics.divergence === undefined
        ? NOT_COLLECTED
        : divergenceSection(metrics.divergence),
    ),
    section(
      "Duplicate stories",
      metrics.duplicates === undefined
        ? NOT_COLLECTED
        : duplicatesSection(metrics.duplicates),
    ),
    section(
      "Money",
      metrics.cost === undefined ? NOT_COLLECTED : costSection(metrics.cost),
    ),
    section(
      "Speed",
      metrics.speed === undefined ? NOT_COLLECTED : speedSection(metrics.speed),
    ),
    section(
      "Reliability",
      metrics.reliability === undefined
        ? NOT_COLLECTED
        : reliabilitySection(metrics.reliability),
    ),
    section(
      "Trading result",
      metrics.trading === undefined
        ? NOT_COLLECTED
        : tradingSection(metrics.trading),
    ),
    section(
      "Consilium seats",
      metrics.seats === undefined ? NOT_COLLECTED : seatsSection(metrics.seats),
    ),
  );

  return `${parts.join("\n\n")}\n`;
}
