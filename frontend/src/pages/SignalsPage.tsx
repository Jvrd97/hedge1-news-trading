import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { SignalsTable } from "@/components/SignalsTable";
import { useSignalsQuery } from "@/api/signals";

export function SignalsPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useSignalsQuery(50);

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    return <Badge variant="success">{data?.length ?? 0} signals</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — signals</CardTitle>
            {statusBadge()}
          </div>
          <CardDescription>
            LLM analysis pipeline · auto-refreshes every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <SignalsTable items={data ?? []} />
        </CardContent>
      </Card>
    </main>
  );
}
