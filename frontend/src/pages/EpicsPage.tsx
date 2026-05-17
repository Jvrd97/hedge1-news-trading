import { useMemo, useState } from "react";

import {
  useEpicsQuery,
  useRefreshEpicsMutation,
  useSetEpicTradeableMutation,
  type Epic,
} from "@/api/epics";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

type Filter = "all" | "tradeable" | "untradeable";

function filterEpics(epics: Epic[], filter: Filter, search: string): Epic[] {
  const needle = search.trim().toLowerCase();
  return epics.filter((e) => {
    if (filter === "tradeable" && !e.tradeable) return false;
    if (filter === "untradeable" && e.tradeable) return false;
    if (needle && !e.epic.toLowerCase().includes(needle)) return false;
    return true;
  });
}

export function EpicsPage() {
  const { data, isLoading, isError, error } = useEpicsQuery();
  const mutation = useSetEpicTradeableMutation();
  const refresh = useRefreshEpicsMutation();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");

  const epics = data ?? [];
  const visible = useMemo(() => filterEpics(epics, filter, search), [epics, filter, search]);
  const tradeableCount = epics.filter((e) => e.tradeable).length;

  return (
    <div className="px-6 py-4 space-y-4">
      <Card>
        <CardHeader>
          <div className="flex items-start justify-between gap-2">
            <div>
              <CardTitle>Capital.com Epics</CardTitle>
              <CardDescription>
                {isLoading
                  ? "Loading…"
                  : `${tradeableCount} of ${epics.length} marked tradeable. Click an epic to toggle.`}
              </CardDescription>
            </div>
            <Button
              size="sm"
              variant="outline"
              onClick={() => refresh.mutate()}
              disabled={refresh.isPending}
              title="Fetch all epics from Capital.com (fallback if auto-load failed)"
            >
              {refresh.isPending ? "Fetching…" : "Fetch from Capital.com"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex items-center gap-2 flex-wrap">
            <input
              type="text"
              placeholder="Filter by epic…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="px-3 py-1 rounded border border-border bg-background text-sm w-64"
            />
            <FilterButton current={filter} value="all" onClick={setFilter}>
              All
            </FilterButton>
            <FilterButton current={filter} value="tradeable" onClick={setFilter}>
              Tradeable
            </FilterButton>
            <FilterButton current={filter} value="untradeable" onClick={setFilter}>
              Untradeable
            </FilterButton>
          </div>

          {isError ? (
            <p className="text-destructive text-sm">
              Failed to load epics: {error instanceof Error ? error.message : "unknown error"}
            </p>
          ) : null}
          {mutation.isError ? (
            <p className="text-destructive text-sm">
              Update failed:{" "}
              {mutation.error instanceof Error ? mutation.error.message : "unknown error"}
            </p>
          ) : null}
          {refresh.isError ? (
            <p className="text-destructive text-sm">
              Refresh failed:{" "}
              {refresh.error instanceof Error ? refresh.error.message : "unknown error"}
              {" "}— Capital.com may have rate-limited the walk. Try again in a few seconds.
            </p>
          ) : null}
          {refresh.isSuccess && refresh.data ? (
            <p className="text-muted-foreground text-sm">
              Fetched {refresh.data.fetched} epics from Capital.com.
            </p>
          ) : null}

          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-2">
            {visible.map((epic) => (
              <EpicRow
                key={epic.epic}
                epic={epic}
                pending={mutation.isPending && mutation.variables?.epic === epic.epic}
                onClick={() =>
                  mutation.mutate({ epic: epic.epic, tradeable: !epic.tradeable })
                }
              />
            ))}
          </div>
          {!isLoading && visible.length === 0 ? (
            <p className="text-muted-foreground text-sm">No epics match the filter.</p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}

function FilterButton({
  current,
  value,
  onClick,
  children,
}: {
  current: Filter;
  value: Filter;
  onClick: (v: Filter) => void;
  children: React.ReactNode;
}) {
  const active = current === value;
  return (
    <Button
      variant={active ? "default" : "outline"}
      size="sm"
      onClick={() => onClick(value)}
    >
      {children}
    </Button>
  );
}

function EpicRow({
  epic,
  pending,
  onClick,
}: {
  epic: Epic;
  pending: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={pending}
      className={[
        "flex items-center justify-between gap-2 px-3 py-2 rounded border text-left text-sm transition-colors",
        epic.tradeable
          ? "border-green-700 bg-green-950/30 hover:bg-green-900/40"
          : "border-border bg-card hover:bg-accent",
        pending ? "opacity-50 cursor-wait" : "",
      ].join(" ")}
    >
      <span className="font-mono truncate">{epic.epic}</span>
      <Badge variant={epic.tradeable ? "success" : "secondary"}>
        {epic.tradeable ? "ON" : "OFF"}
      </Badge>
    </button>
  );
}
