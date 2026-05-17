import type { TradeStatus } from "@/api/trades";
import { Badge } from "@/components/ui/badge";

// FSM-state -> colour. PENDING=yellow, SENT=blue, CONFIRMED=green, FAILED=red.
// CLOSED is a derived label (closed_at IS NOT NULL on a CONFIRMED row) — the
// FSM has no terminal "closed" state, but the UI shouldn't keep calling a
// stop-lossed position "confirmed".
const STATUS_STYLES: Record<TradeStatus | "CLOSED", string> = {
  PENDING: "bg-yellow-500/15 text-yellow-500 border-yellow-500/30",
  SENT: "bg-blue-500/15 text-blue-400 border-blue-500/30",
  CONFIRMED: "bg-green-500/15 text-green-500 border-green-500/30",
  FAILED: "bg-red-500/15 text-red-500 border-red-500/30",
  CLOSED: "bg-slate-500/15 text-slate-300 border-slate-500/30",
};

export function StatusBadge({
  status,
  closed = false,
}: {
  status: TradeStatus;
  closed?: boolean;
}) {
  const label = closed ? "CLOSED" : status;
  return (
    <Badge variant="outline" className={STATUS_STYLES[label]}>
      {label.toLowerCase()}
    </Badge>
  );
}
