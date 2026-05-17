import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { AccountCard } from "@/components/AccountCard";
import { useAccountQuery, useSyncAccountMutation } from "@/api/account";

export function AccountPage() {
  const { data, isLoading, isError, dataUpdatedAt } = useAccountQuery();
  const syncMutation = useSyncAccountMutation();

  const statusBadge = () => {
    if (syncMutation.isPending) return <Badge variant="secondary">syncing…</Badge>;
    if (isLoading) return <Badge variant="secondary">loading…</Badge>;
    if (isError) return <Badge variant="destructive">error</Badge>;
    if (data === null) return <Badge variant="outline">no snapshot</Badge>;
    return <Badge variant="success">synced</Badge>;
  };

  const lastUpdated = dataUpdatedAt
    ? new Date(dataUpdatedAt).toLocaleTimeString()
    : null;

  const syncError = syncMutation.error?.message;

  return (
    <main className="min-h-dvh bg-background text-foreground p-3 sm:p-6 md:p-8">
      <Card className="w-full max-w-5xl mx-auto">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle>hedge1 — account</CardTitle>
            <div className="flex items-center gap-2">
              {statusBadge()}
              <Button
                size="sm"
                variant="outline"
                onClick={() => syncMutation.mutate()}
                disabled={syncMutation.isPending}
              >
                {syncMutation.isPending ? "Syncing…" : "Sync now"}
              </Button>
            </div>
          </div>
          <CardDescription>
            Capital.com demo balance · auto-refreshes every 30 s
            {lastUpdated ? ` · last updated ${lastUpdated}` : ""}
            {data
              ? ` · account ${data.account_id} · synced ${new Date(data.synced_at).toLocaleString()}`
              : ""}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          {data ? (
            <AccountCard snapshot={data} />
          ) : (
            <p className="text-sm text-muted-foreground">
              No account snapshot yet — click{" "}
              <span className="font-medium">Sync now</span> or run{" "}
              <code className="font-mono px-1 py-0.5 rounded bg-muted">
                hedge1-cli sync-account
              </code>
              .
            </p>
          )}
          {syncError ? (
            <p className="text-sm text-destructive font-mono">{syncError}</p>
          ) : null}
        </CardContent>
      </Card>
    </main>
  );
}
