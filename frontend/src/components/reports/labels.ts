// [review:need-review] reports-copy-01
// summary: the report's key→label maps in one place, so the tables on screen
// and the text the copy button produces cannot drift apart.
/**
 * What each key the backend sends is called on screen.
 *
 * These lived as private constants inside the table that rendered them, which
 * was fine while the tables were the only reader. The copy button is a second
 * reader of the same keys: duplicating the maps would mean a renamed label
 * silently disagreeing with the copied text, so they moved here.
 *
 * Every map is looked up through `labelFor`, which falls back to the raw key —
 * a key added by the backend and not yet named here must still be readable,
 * not blank.
 */

/** Funnel stages, in the order the backend returns them. */
export const STAGE_LABELS: Readonly<Record<string, string>> = {
  news: "News ingested",
  relevant: "Relevant to an asset",
  syntheses: "Syntheses produced",
  signals: "Signals emitted",
  intents: "Intents approved",
  executed: "Trades executed",
};

/** Aggregator decision tags. */
export const REASON_LABELS: Readonly<Record<string, string>> = {
  veto: "Critic veto",
  scatter: "Votes cast, no majority",
  no_votes: "Every seat abstained",
  prices_missing: "Majority, but no price levels",
  unanimous: "Unanimous",
  majority: "Majority",
  unrecorded: "No tag recorded",
};

/** How stage 2 departed from stage 1. */
export const DIVERGENCE_LABELS: Readonly<Record<string, string>> = {
  dropped: "Stage 2 dropped a direction",
  invented: "Stage 2 direction nobody proposed",
  flipped: "Stage 2 reversed stage 1",
};

/** Pipeline stages money is charged to. */
export const COST_STAGE_LABELS: Readonly<Record<string, string>> = {
  filter: "Relevance filter",
  classifier: "Classifier (stage 1)",
  consilium: "Consilium (stage 3)",
  other: "Unrecognised tag",
};

/** Stages latency is measured on. */
export const LATENCY_STAGE_LABELS: Readonly<Record<string, string>> = {
  classification: "Classification",
  synthesis: "Synthesis",
};

/** Orchestrator run states. */
export const RUN_STATUS_LABELS: Readonly<Record<string, string>> = {
  running: "Still running",
  completed: "Completed",
  failed: "Failed",
  other: "Unrecognised state",
};

/** Trade FSM states. PENDING and SENT never resolved either way. */
export const TRADE_STATUS_LABELS: Readonly<Record<string, string>> = {
  PENDING: "Pending",
  SENT: "Sent to broker",
  CONFIRMED: "Confirmed",
  FAILED: "Refused",
};

/** Which level a position was closed at. */
export const EXIT_LABELS: Readonly<Record<string, string>> = {
  take_profit: "Take profit reached",
  stop_loss: "Stop loss hit",
  other: "Closed at neither level",
};

/** The label for a key, or the key itself when nothing has named it yet. */
export function labelFor(
  labels: Readonly<Record<string, string>>,
  key: string,
): string {
  return labels[key] ?? key;
}
