import type { AccountSnapshot } from "@/api/account";

interface MetricProps {
  label: string;
  value: string;
  hint?: string;
}

function Metric({ label, value, hint }: MetricProps) {
  return (
    <div className="flex flex-col gap-1 rounded-md border border-border bg-card/50 p-4">
      <span className="text-xs uppercase tracking-wider text-muted-foreground">{label}</span>
      <span className="text-2xl font-mono">{value}</span>
      {hint ? <span className="text-xs text-muted-foreground">{hint}</span> : null}
    </div>
  );
}

interface AccountCardProps {
  snapshot: AccountSnapshot;
}

export function AccountCard({ snapshot }: AccountCardProps) {
  const fmt = (amount: string) => `${amount} ${snapshot.currency}`;
  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
      <Metric label="Balance" value={fmt(snapshot.balance)} />
      <Metric label="Available" value={fmt(snapshot.available)} />
      <Metric label="P&L" value={fmt(snapshot.profit_loss)} />
      <Metric
        label="Equity"
        value={fmt(snapshot.equity)}
        hint="balance + p&l"
      />
    </div>
  );
}
