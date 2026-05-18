import { useEffect, useMemo, useState } from "react";

import {
  useEpicsQuery,
  useRefreshEpicsMutation,
  useSuggestKeywordsMutation,
  useUpdateEpicMutation,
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
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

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
  const refresh = useRefreshEpicsMutation();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Epic | null>(null);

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
                  : `${tradeableCount} of ${epics.length} marked tradeable. Click an epic to edit.`}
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
                onClick={() => setEditing(epic)}
              />
            ))}
          </div>
          {!isLoading && visible.length === 0 ? (
            <p className="text-muted-foreground text-sm">No epics match the filter.</p>
          ) : null}
        </CardContent>
      </Card>

      {editing ? (
        <EditEpicDialog
          epic={editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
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

function EpicRow({ epic, onClick }: { epic: Epic; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={[
        "flex items-center justify-between gap-2 px-3 py-2 rounded border text-left text-sm transition-colors",
        epic.tradeable
          ? "border-green-700 bg-green-950/30 hover:bg-green-900/40"
          : "border-border bg-card hover:bg-accent",
      ].join(" ")}
      title={epic.keyword ?? "no keyword set"}
    >
      <span className="font-mono truncate">{epic.epic}</span>
      <Badge variant={epic.tradeable ? "success" : "secondary"}>
        {epic.tradeable ? "ON" : "OFF"}
      </Badge>
    </button>
  );
}

function EditEpicDialog({ epic, onClose }: { epic: Epic; onClose: () => void }) {
  const update = useUpdateEpicMutation();
  const suggest = useSuggestKeywordsMutation();
  const [tradeable, setTradeable] = useState(epic.tradeable);
  const [keyword, setKeyword] = useState(epic.keyword ?? "");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const dirty =
    tradeable !== epic.tradeable || keyword !== (epic.keyword ?? "");

  const handleSuggest = async () => {
    const result = await suggest.mutateAsync({ epic: epic.epic });
    setKeyword(result.keyword);
  };

  const handleSave = async () => {
    await update.mutateAsync({
      epic: epic.epic,
      tradeable: tradeable !== epic.tradeable ? tradeable : undefined,
      keyword: keyword !== (epic.keyword ?? "") ? keyword : undefined,
    });
    onClose();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-md mx-4 rounded-lg border border-border bg-card p-5 shadow-xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold font-mono">{epic.epic}</h2>
            <p className="text-xs text-muted-foreground">
              Edit news-search keyword and tradeable flag.
            </p>
          </div>
          <Badge variant={tradeable ? "success" : "secondary"}>
            {tradeable ? "ON" : "OFF"}
          </Badge>
        </div>

        <div className="space-y-2">
          <Label htmlFor="epic-keyword">Currents API keywords</Label>
          <Input
            id="epic-keyword"
            value={keyword}
            placeholder="e.g. oil, oil price, crude, OPEC"
            onChange={(e) => setKeyword(e.target.value)}
            disabled={suggest.isPending}
          />
          <div className="flex items-center justify-between gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={handleSuggest}
              disabled={suggest.isPending}
              title="Ask GPT-5.5 to draft a keyword string"
            >
              {suggest.isPending ? "Asking AI…" : "Fill with AI"}
            </Button>
            {suggest.isError ? (
              <span className="text-destructive text-xs">
                {suggest.error instanceof Error ? suggest.error.message : "AI failed"}
              </span>
            ) : null}
          </div>
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border pt-3">
          <Button
            type="button"
            variant={tradeable ? "default" : "outline"}
            size="sm"
            onClick={() => setTradeable((v) => !v)}
          >
            {tradeable ? "Tradeable: ON" : "Tradeable: OFF"}
          </Button>
          <div className="flex items-center gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={onClose}>
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={handleSave}
              disabled={!dirty || update.isPending}
            >
              {update.isPending ? "Saving…" : "Save"}
            </Button>
          </div>
        </div>

        {update.isError ? (
          <p className="text-destructive text-xs">
            Save failed:{" "}
            {update.error instanceof Error ? update.error.message : "unknown error"}
          </p>
        ) : null}
      </div>
    </div>
  );
}
