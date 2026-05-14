import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { AccountCard } from "@/components/AccountCard";
import { useAccountQuery } from "@/api/account";

export function AccountPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useAccountQuery();

  const statusBadge = () => {
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    if (data === null) return <Badge variant="outline">no snapshot</Badge>;
    return <Badge variant="success">synced</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  return (
    <main className="min-h-dvh bg-background text-foreground p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — account</CardTitle>
            {statusBadge()}
          </div>
          <CardDescription>
            Capital.com demo balance · auto-refreshes every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
            {data
              ? ` · account ${data.account_id} · synced ${new Date(data.synced_at).toLocaleString()}`
              : ""}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {data ? (
            <AccountCard snapshot={data} />
          ) : (
            <p className="text-sm text-muted-foreground">
              No account snapshot yet — run{" "}
              <code className="font-mono px-1 py-0.5 rounded bg-muted">
                hedge1-cli sync-account
              </code>
              .
            </p>
          )}
        </CardContent>
      </Card>
    </main>
  );
}
