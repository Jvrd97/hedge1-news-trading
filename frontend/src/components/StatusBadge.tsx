import type { TradeStatus } from "@/api/trades";
import { Badge } from "@/components/ui/badge";

// FSM-state -> colour. PENDING=yellow, SENT=blue, CONFIRMED=green, FAILED=red.
const STATUS_STYLES: Record<TradeStatus, string> = {
  PENDING: "bg-yellow-500/15 text-yellow-500 border-yellow-500/30",
  SENT: "bg-blue-500/15 text-blue-400 border-blue-500/30",
  CONFIRMED: "bg-green-500/15 text-green-500 border-green-500/30",
  FAILED: "bg-red-500/15 text-red-500 border-red-500/30",
};

export function StatusBadge({ status }: { status: TradeStatus }) {
  return (
    <Badge variant="outline" className={STATUS_STYLES[status]}>
      {status.toLowerCase()}
    </Badge>
  );
}
