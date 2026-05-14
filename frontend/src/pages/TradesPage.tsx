import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { TradesTable } from "@/components/TradesTable";
import { useTradesQuery } from "@/api/trades";

export function TradesPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useTradesQuery(50);

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} trades</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
      <Card className="w-full max-w-6xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — trades</CardTitle>
            {statusBadge()}
          </div>
          <CardDescription>
            Capital.com demo executions · auto-refreshes every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <TradesTable items={data ?? []} />
        </CardContent>
      </Card>
    </main>
  );
}
