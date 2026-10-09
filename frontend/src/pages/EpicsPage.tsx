// [review:need-review] news-themes
// summary: epics admin page; the news-themes card sits under the epics list
import { useEffect, useMemo, useState } from "react";

import {
  useEpicStatsQuery,
  useEpicSignalsQuery,
} from "@/api/epicStats";
import {
  useEpicsQuery,
  useRefreshEpicsMutation,
  useSuggestKeywordsMutation,
  useUpdateEpicMutation,
  type Epic,
} from "@/api/epics";
import { NewsThemesCard } from "@/components/NewsThemesCard";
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
    if (
      needle &&
      !e.epic.toLowerCase().includes(needle) &&
      !(e.name ?? "").toLowerCase().includes(needle)
    )
      return false;
    return true;
  });
}

export function EpicsPage() {
  const { data, isLoading, isError, error } = useEpicsQuery();
  const refresh = useRefreshEpicsMutation();
  const [filter, setFilter] = useState<Filter>("all");
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Epic | null>(null);
  const [statsFor, setStatsFor] = useState<Epic | null>(null);

  const epics = data ?? [];
  const visible = useMemo(() => filterEpics(epics, filter, search), [epics, filter, search]);
  const tradeableCount = epics.filter((e) => e.tradeable).length;
  const tradeableSet = useMemo(
    () => new Set(epics.filter((e) => e.tradeable).map((e) => e.epic)),
    [epics],
  );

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
                  : `${tradeableCount} of ${epics.length} marked tradeable. Toggle ON/OFF and leverage inline; click a row to edit the keyword.`}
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
              placeholder="Filter by epic or name…"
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
                onStats={() => setStatsFor(epic)}
              />
            ))}
          </div>
          {!isLoading && visible.length === 0 ? (
            <p className="text-muted-foreground text-sm">No epics match the filter.</p>
          ) : null}
        </CardContent>
      </Card>

      <NewsThemesCard tradeable={tradeableSet} />

      {editing ? (
        <EditEpicDialog
          epic={editing}
          onClose={() => setEditing(null)}
        />
      ) : null}
      {statsFor ? (
        <EpicStatsDialog
          epic={statsFor}
          onClose={() => setStatsFor(null)}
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

function EpicRow({
  epic,
  onClick,
  onStats,
}: {
  epic: Epic;
  onClick: () => void;
  onStats: () => void;
}) {
  const update = useUpdateEpicMutation();
  // Local mirror of the leverage cell so typing doesn't fight the query; reset
  // whenever the server value changes (after a save / refetch).
  const [lev, setLev] = useState(
    epic.leverage !== null ? String(epic.leverage) : "",
  );
  useEffect(() => {
    setLev(epic.leverage !== null ? String(epic.leverage) : "");
  }, [epic.leverage]);

  const toggleTradeable = () => {
    if (update.isPending) return;
    update.mutate({ epic: epic.epic, tradeable: !epic.tradeable });
  };

  const commitLeverage = () => {
    const trimmed = lev.trim();
    const next = trimmed === "" ? null : Number(trimmed);
    if (next === epic.leverage) return;
    const valid =
      next === null ||
      (Number.isFinite(next) && Number.isInteger(next) && next > 0);
    if (!valid) {
      // Revert an invalid edit to the last good server value.
      setLev(epic.leverage !== null ? String(epic.leverage) : "");
      return;
    }
    update.mutate({ epic: epic.epic, leverage: next });
  };

  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={(e) => {
        if (e.key === "Enter") onClick();
      }}
      className={[
        "flex items-center justify-between gap-2 px-3 py-2 rounded border text-sm transition-colors cursor-pointer",
        epic.tradeable
          ? "border-green-700 bg-green-950/30 hover:bg-green-900/40"
          : "border-border bg-card hover:bg-accent",
      ].join(" ")}
      title={epic.keyword ?? "no keyword set"}
    >
      <span className="flex-1 text-left truncate">
        <span className="font-mono">{epic.epic}</span>
        {epic.name && (
          <span className="text-muted-foreground ml-2">{epic.name}</span>
        )}
      </span>
      <div className="flex items-center gap-1" onClick={(e) => e.stopPropagation()}>
        <input
          type="number"
          inputMode="numeric"
          min={1}
          step={1}
          value={lev}
          placeholder="20"
          aria-label={`Leverage for ${epic.epic}`}
          title="Leverage (blank = default 20x). Enter to apply."
          onClick={(e) => e.stopPropagation()}
          onChange={(e) => setLev(e.target.value)}
          onBlur={commitLeverage}
          onKeyDown={(e) => {
            e.stopPropagation();
            if (e.key === "Enter") e.currentTarget.blur();
          }}
          disabled={update.isPending}
          className="w-12 rounded border border-border bg-background px-1 py-0.5 text-right font-mono text-[10px] tabular-nums"
        />
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            toggleTradeable();
          }}
          disabled={update.isPending}
          aria-pressed={epic.tradeable}
          title="Toggle tradeable"
          className="cursor-pointer"
        >
          <Badge variant={epic.tradeable ? "success" : "secondary"}>
            {epic.tradeable ? "ON" : "OFF"}
          </Badge>
        </button>
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onStats();
          }}
          title="View stats"
          aria-label={`View stats for ${epic.epic}`}
          className="h-6 w-6 inline-flex items-center justify-center rounded border border-border bg-card text-[11px] hover:bg-accent"
        >
          📊
        </button>
      </div>
    </div>
  );
}

function StatTile({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "positive" | "negative";
}) {
  const cls =
    tone === "positive"
      ? "text-emerald-400"
      : tone === "negative"
        ? "text-red-400"
        : "";
  return (
    <div className="rounded border border-border p-2">
      <div className="text-[10px] uppercase text-muted-foreground tracking-wide">
        {label}
      </div>
      <div className={`text-sm font-mono tabular-nums ${cls}`}>{value}</div>
    </div>
  );
}

function formatPct(value: number | null): string {
  if (value === null) return "—";
  return `${(value * 100).toFixed(0)}%`;
}

function EpicStatsDialog({
  epic,
  onClose,
}: {
  epic: Epic;
  onClose: () => void;
}) {
  const stats = useEpicStatsQuery(epic.epic);
  const signals = useEpicSignalsQuery(epic.epic, 100);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const realized = stats.data ? Number(stats.data.realized) : 0;
  const realizedTone =
    realized > 0 ? "positive" : realized < 0 ? "negative" : undefined;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        className="w-full max-w-3xl mx-4 max-h-[90dvh] overflow-y-auto rounded-lg border border-border bg-card p-5 shadow-xl space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-2">
          <div>
            <h2 className="text-lg font-semibold font-mono">{epic.epic}</h2>
            <p className="text-xs text-muted-foreground">
              All-time signal &amp; execution stats. Closes via Esc.
            </p>
          </div>
          <Badge variant={epic.tradeable ? "success" : "secondary"}>
            {epic.tradeable ? "ON" : "OFF"}
          </Badge>
        </div>

        {stats.isLoading ? (
          <p className="text-sm text-muted-foreground">Loading stats…</p>
        ) : stats.isError || !stats.data ? (
          <p className="text-destructive text-sm">
            Failed to load stats:{" "}
            {stats.error instanceof Error ? stats.error.message : "unknown"}
          </p>
        ) : (
          <>
            <div>
              <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
                Funnel
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <StatTile
                  label="Signals"
                  value={String(stats.data.signals_count)}
                />
                <StatTile
                  label="Filled / signals"
                  value={`${stats.data.filled} / ${stats.data.signals_count}`}
                />
                <StatTile
                  label="Execution rate"
                  value={formatPct(stats.data.execution_rate)}
                />
                <StatTile
                  label="Win rate"
                  value={formatPct(stats.data.win_rate)}
                />
              </div>
            </div>

            <div>
              <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
                Outcomes
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <StatTile
                  label="Wins"
                  value={String(stats.data.wins)}
                  tone="positive"
                />
                <StatTile
                  label="Losses"
                  value={String(stats.data.losses)}
                  tone="negative"
                />
                <StatTile
                  label="Closed"
                  value={String(stats.data.closed)}
                />
                <StatTile
                  label="Realized P&L"
                  value={`${realized >= 0 ? "+" : ""}${realized.toFixed(2)}`}
                  tone={realizedTone}
                />
              </div>
            </div>
          </>
        )}

        <div>
          <div className="text-[10px] uppercase text-muted-foreground tracking-wide mb-1">
            Recent signals
          </div>
          {signals.isLoading ? (
            <p className="text-sm text-muted-foreground">Loading signals…</p>
          ) : signals.isError || !signals.data ? (
            <p className="text-destructive text-sm">
              Failed to load signals:{" "}
              {signals.error instanceof Error
                ? signals.error.message
                : "unknown"}
            </p>
          ) : signals.data.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No signals yet for this epic.
            </p>
          ) : (
            <div className="border border-border rounded overflow-hidden">
              <table className="w-full text-xs">
                <thead className="bg-muted/30 text-muted-foreground">
                  <tr>
                    <th className="text-left px-2 py-1">When</th>
                    <th className="text-left px-2 py-1">Dir</th>
                    <th className="text-right px-2 py-1">Conf</th>
                    <th className="text-left px-2 py-1">News</th>
                    <th className="text-left px-2 py-1">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {signals.data.slice(0, 50).map((s) => (
                    <tr key={s.id} className="border-t border-border">
                      <td className="px-2 py-1 font-mono text-[11px]">
                        {new Date(s.created_at).toLocaleString()}
                      </td>
                      <td
                        className={`px-2 py-1 font-semibold ${
                          s.direction === "BUY"
                            ? "text-emerald-400"
                            : s.direction === "SELL"
                              ? "text-red-400"
                              : "text-muted-foreground"
                        }`}
                      >
                        {s.direction}
                      </td>
                      <td className="px-2 py-1 text-right tabular-nums">
                        {s.confidence.toFixed(2)}
                      </td>
                      <td className="px-2 py-1 truncate max-w-[280px]">
                        <a
                          href={s.news_url}
                          target="_blank"
                          rel="noreferrer"
                          className="hover:underline"
                          title={s.news_title}
                        >
                          {s.news_title}
                        </a>
                      </td>
                      <td className="px-2 py-1 text-muted-foreground">
                        {s.processed_at ? "processed" : "pending"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="flex justify-end pt-2 border-t border-border">
          <Button type="button" variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  );
}

function EditEpicDialog({ epic, onClose }: { epic: Epic; onClose: () => void }) {
  const update = useUpdateEpicMutation();
  const suggest = useSuggestKeywordsMutation();
  const [tradeable, setTradeable] = useState(epic.tradeable);
  const [keyword, setKeyword] = useState(epic.keyword ?? "");
  const [leverageInput, setLeverageInput] = useState(
    epic.leverage !== null ? String(epic.leverage) : "",
  );

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const parsedLeverage = leverageInput.trim() === "" ? null : Number(leverageInput);
  const leverageValid =
    parsedLeverage === null ||
    (Number.isFinite(parsedLeverage) && Number.isInteger(parsedLeverage) && parsedLeverage > 0);
  const leverageDirty = parsedLeverage !== epic.leverage;
  const dirty =
    tradeable !== epic.tradeable ||
    keyword !== (epic.keyword ?? "") ||
    leverageDirty;

  const handleSuggest = async () => {
    const result = await suggest.mutateAsync({ epic: epic.epic });
    setKeyword(result.keyword);
  };

  const handleSave = async () => {
    await update.mutateAsync({
      epic: epic.epic,
      tradeable: tradeable !== epic.tradeable ? tradeable : undefined,
      keyword: keyword !== (epic.keyword ?? "") ? keyword : undefined,
      leverage: leverageDirty && leverageValid ? parsedLeverage : undefined,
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

        <div className="space-y-2">
          <Label htmlFor="epic-leverage">Leverage (per-epic override)</Label>
          <Input
            id="epic-leverage"
            type="number"
            inputMode="numeric"
            min={1}
            step={1}
            value={leverageInput}
            placeholder="default 20x"
            onChange={(e) => setLeverageInput(e.target.value)}
          />
          {!leverageValid ? (
            <p className="text-destructive text-xs">
              Leverage must be a positive integer (or empty to clear).
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">
              Empty falls back to the default 20x used by `risk.size_for_signal`.
            </p>
          )}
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
              disabled={!dirty || !leverageValid || update.isPending}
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
