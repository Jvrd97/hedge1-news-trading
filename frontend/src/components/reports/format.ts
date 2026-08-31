// [review:need-review] selfreview-04
// summary: shared formatters for the report blocks — durations, money,
// percentages and instants, each with one rendering of "no value".
/**
 * How a report renders the values every block shares.
 *
 * One rule throughout: a missing value is an em dash, never a zero. Zero is a
 * measurement; "—" is the absence of one, and a table that prints both the
 * same way makes a period with no data look like a period that failed.
 */

const MS_PER_SECOND = 1000;

/** Below this a duration reads better in milliseconds than in seconds. */
const SECONDS_THRESHOLD_MS = MS_PER_SECOND;

const MS_PER_MINUTE = 60 * MS_PER_SECOND;
const MS_PER_HOUR = 60 * MS_PER_MINUTE;

export function formatMs(value: number | null): string {
  if (value === null) return "—";
  return value < SECONDS_THRESHOLD_MS
    ? `${value} ms`
    : `${(value / MS_PER_SECOND).toFixed(1)} s`;
}

/**
 * A span a position was held for, rather than a call latency: minutes up to an
 * hour, hours beyond it. Seconds would be false precision on a hold time.
 */
export function formatDuration(ms: number | null): string {
  if (ms === null) return "—";
  return ms < MS_PER_HOUR
    ? `${(ms / MS_PER_MINUTE).toFixed(1)} min`
    : `${(ms / MS_PER_HOUR).toFixed(1)} h`;
}

/**
 * Money arrives as a fixed-scale decimal string. Trailing zeros are trimmed as
 * text — parsing it into a float to print it is how "0.000001" becomes "1e-6".
 */
export function formatMoney(value: string | null): string {
  if (value === null) return "—";
  const trimmed = value.includes(".")
    ? value.replace(/0+$/, "").replace(/\.$/, "")
    : value;
  return `$${trimmed}`;
}

/**
 * A signed decimal string — a P&L, which can be negative and whose sign is the
 * whole point. The minus is moved in front of the unit, and a positive value
 * is marked with a plus so a win never reads as an unlabelled magnitude.
 */
export function formatSignedMoney(value: string | null): string {
  if (value === null) return "—";
  const negative = value.startsWith("-");
  const digits = negative ? value.slice(1) : value;
  const trimmed = digits.includes(".")
    ? digits.replace(/0+$/, "").replace(/\.$/, "")
    : digits;
  if (negative) return `-${trimmed}`;
  return Number(trimmed) === 0 ? trimmed : `+${trimmed}`;
}

export function formatMoment(iso: string): string {
  const parsed = new Date(iso);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleString();
}

export function formatPct(value: number | null): string {
  return value === null ? "—" : `${value.toFixed(1)}%`;
}
