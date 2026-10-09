// [review:need-review] claude-accounts
// summary: header badge shows the Claude account ladder; added the Chat route and its nav entry.
import {
  QueryClient,
  QueryClientProvider,
  useIsFetching,
  useIsMutating,
} from "@tanstack/react-query";
import { useEffect, useState, useCallback, useRef } from "react";

import { useLlmHealthQuery, type LlmHealth } from "@/api/llm";
import { Badge } from "@/components/ui/badge";
import { AccountPage } from "@/pages/AccountPage";
import { AiPage } from "@/pages/AiPage";
import { ChartPage } from "@/pages/ChartPage";
import { ChatPage } from "@/pages/ChatPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { DockerLogsPage } from "@/pages/DockerLogsPage";
import { EpicsPage } from "@/pages/EpicsPage";
import { HealthPage } from "@/pages/HealthPage";
import { LogsPage } from "@/pages/LogsPage";
import { SettingsPage } from "@/pages/SettingsPage";
import { NewsPage } from "@/pages/NewsPage";
import { ReportsPage } from "@/pages/ReportsPage";
import { RunsPage } from "@/pages/RunsPage";
import { SignalsPage } from "@/pages/SignalsPage";
import { TickersPage } from "@/pages/TickersPage";
import { TradesPage } from "@/pages/TradesPage";

import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

type Route =
  | "dashboard"
  | "health"
  | "news"
  | "signals"
  | "trades"
  | "tickers"
  | "epics"
  | "runs"
  | "reports"
  | "chat"
  | "ai"
  | "account"
  | "logs"
  | "docker"
  | "settings"
  | "chart";

interface ChartRouteParams {
  asset: string;
  aroundRunId: number | null;
  initialSynthesisId: number | null;
}

const ROUTES: ReadonlyArray<{ key: Route; label: string }> = [
  { key: "dashboard", label: "Dashboard" },
  { key: "health", label: "Health" },
  { key: "news", label: "News" },
  { key: "signals", label: "Signals" },
  { key: "trades", label: "Trades" },
  { key: "tickers", label: "Tickers" },
  { key: "epics", label: "Epics" },
  { key: "runs", label: "Runs" },
  { key: "reports", label: "Reports" },
  { key: "chat", label: "Chat" },
  { key: "ai", label: "AI" },
  { key: "account", label: "Account" },
  { key: "logs", label: "Logs" },
  { key: "docker", label: "Docker" },
  { key: "settings", label: "Settings" },
];

function getRoute(): Route {
  const hash = window.location.hash;
  if (hash === "" || hash === "#/") return "dashboard";
  if (hash.startsWith("#/chart/")) return "chart";
  for (const r of ROUTES) {
    if (hash === `#/${r.key}`) return r.key;
  }
  return "dashboard";
}

function parseChartParams(): ChartRouteParams {
  // Hash shape: `#/chart/<asset>?around=<run_id>&synthesis=<id>`
  const hash = window.location.hash;
  const rest = hash.slice("#/chart/".length);
  const [assetPart, queryPart = ""] = rest.split("?");
  const asset = decodeURIComponent(assetPart ?? "");
  const params = new URLSearchParams(queryPart);
  const aroundRaw = params.get("around");
  const synthRaw = params.get("synthesis");
  const aroundRunId =
    aroundRaw !== null && /^\d+$/.test(aroundRaw) ? Number(aroundRaw) : null;
  const initialSynthesisId =
    synthRaw !== null && /^\d+$/.test(synthRaw) ? Number(synthRaw) : null;
  return { asset, aroundRunId, initialSynthesisId };
}

function currentLabel(route: Route): string {
  return ROUTES.find(r => r.key === route)?.label ?? "Dashboard";
}

type BadgeVariant = "success" | "secondary" | "destructive";

interface ConfigRow {
  label: string;
  value: string;
}

function ConfigPopover({
  title,
  rows,
  onClose,
}: {
  title: string;
  rows: ConfigRow[];
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  return (
    <div
      ref={ref}
      role="dialog"
      className="absolute right-0 top-full mt-2 z-30 w-72 rounded-md border border-border bg-popover text-popover-foreground shadow-md p-3"
    >
      <div className="text-xs font-semibold mb-2 text-muted-foreground uppercase tracking-wide">
        {title}
      </div>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        {rows.map(r => (
          <div key={r.label} className="contents">
            <dt className="text-muted-foreground">{r.label}</dt>
            <dd className="font-mono break-all">{r.value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function ClickableBadge({
  variant,
  label,
  title,
  popoverTitle,
  rows,
}: {
  variant: BadgeVariant;
  label: string;
  title?: string;
  popoverTitle: string;
  rows: ConfigRow[];
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className="cursor-pointer focus:outline-none"
        aria-expanded={open}
      >
        <Badge variant={variant} title={title}>
          {label}
        </Badge>
      </button>
      {open && (
        <ConfigPopover
          title={popoverTitle}
          rows={rows}
          onClose={() => setOpen(false)}
        />
      )}
    </div>
  );
}

function accountState(limitedUntil: string | null): string {
  if (limitedUntil === null) return "ready";
  return `limit until ${new Date(limitedUntil).toLocaleString()}`;
}

function claudeRows(data: LlmHealth): ConfigRow[] {
  const config = data.claude_config;
  return [
    ...config.accounts.map(account => ({
      label: account.name,
      value: accountState(account.limited_until),
    })),
    { label: "filter", value: config.filter_model },
    { label: "narrator", value: config.narrator_model },
    { label: "relevance ≥", value: config.relevance_threshold.toFixed(2) },
    { label: "cli binary", value: config.binary_present ? "present" : "missing" },
  ];
}

const CLAUDE_VARIANT: Record<LlmHealth["claude"], BadgeVariant> = {
  ready: "success",
  limited: "destructive",
  missing: "destructive",
};

function LlmStatusBadges() {
  const { data, isLoading, isError } = useLlmHealthQuery();
  if (isLoading) return <Badge variant="secondary">llm…</Badge>;
  if (isError || !data) return <Badge variant="destructive">llm:off</Badge>;

  return (
    <ClickableBadge
      variant={CLAUDE_VARIANT[data.claude]}
      label={`claude:${data.claude}`}
      popoverTitle="Claude accounts"
      rows={claudeRows(data)}
    />
  );
}

function Nav({ current }: { current: Route }) {
  const [open, setOpen] = useState(false);

  // Auto-close the mobile drawer whenever the route changes — the user is
  // already where they wanted to go, no reason to keep the overlay open.
  useEffect(() => {
    setOpen(false);
  }, [current]);

  const linkClass = (route: Route) =>
    [
      "px-3 py-2 rounded text-sm font-medium transition-colors",
      current === route
        ? "bg-accent text-accent-foreground"
        : "text-muted-foreground hover:text-foreground",
    ].join(" ");

  return (
    <nav
      className="fixed top-0 left-0 right-0 z-20 bg-background/80 backdrop-blur border-b border-border"
      style={{ paddingTop: "env(safe-area-inset-top)" }}
    >
      {/* Desktop row: full link strip; hidden on small screens. */}
      <div className="hidden md:flex items-center gap-2 px-6 py-3">
        {ROUTES.map(r => (
          <a key={r.key} href={`#/${r.key}`} className={linkClass(r.key)}>
            {r.label}
          </a>
        ))}
        <div className="ml-auto flex items-center gap-2">
          <LlmStatusBadges />
        </div>
      </div>

      {/* Mobile row: current label + status + hamburger. */}
      <div className="flex md:hidden items-center gap-2 px-4 py-2">
        <button
          type="button"
          aria-label={open ? "Close menu" : "Open menu"}
          aria-expanded={open}
          onClick={() => setOpen(v => !v)}
          className="inline-flex items-center justify-center h-10 w-10 rounded text-foreground hover:bg-accent"
        >
          {/* Inline icon — avoids pulling lucide-react for a single glyph here. */}
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            {open ? (
              <>
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </>
            ) : (
              <>
                <line x1="3" y1="6" x2="21" y2="6" />
                <line x1="3" y1="12" x2="21" y2="12" />
                <line x1="3" y1="18" x2="21" y2="18" />
              </>
            )}
          </svg>
        </button>
        <span className="font-semibold truncate">{currentLabel(current)}</span>
        <div className="ml-auto flex items-center gap-1">
          <LlmStatusBadges />
        </div>
      </div>

      {open && (
        <div className="md:hidden border-t border-border bg-background">
          <div className="grid grid-cols-2 gap-1 px-3 py-3">
            {ROUTES.map(r => (
              <a
                key={r.key}
                href={`#/${r.key}`}
                className={`${linkClass(r.key)} text-center`}
              >
                {r.label}
              </a>
            ))}
          </div>
        </div>
      )}
    </nav>
  );
}

/** Thin progress strip pinned above the Nav. Visible whenever any React Query
 * is fetching or any mutation is in flight (pull-to-refresh, page load,
 * "Fetch epics" button, etc.). Sits above the notch safe-area inset. */
function GlobalLoadingBar() {
  const fetching = useIsFetching();
  const mutating = useIsMutating();
  const active = fetching + mutating > 0;
  return (
    <div
      aria-hidden
      className="fixed left-0 right-0 z-30 pointer-events-none"
      style={{ top: "env(safe-area-inset-top)", height: "2px" }}
    >
      <div
        className={[
          "h-full bg-primary transition-opacity duration-200",
          active
            ? "opacity-100 animate-[pulse_1s_ease-in-out_infinite]"
            : "opacity-0",
        ].join(" ")}
      />
    </div>
  );
}

export function App() {
  const [route, setRoute] = useState<Route>(getRoute);

  const handleHashChange = useCallback(() => setRoute(getRoute()), []);

  useEffect(() => {
    document.documentElement.classList.add("dark");
    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, [handleHashChange]);

  // Pull-to-refresh for iOS PWA standalone mode (native gesture is suppressed
  // when launched from Home Screen). Triggers full reload when user pulls
  // down >90px from the top of the page.
  useEffect(() => {
    let startY = 0;
    let pulling = false;

    const onTouchStart = (e: TouchEvent) => {
      const touch = e.touches[0];
      if (touch && window.scrollY <= 0) {
        startY = touch.clientY;
        pulling = true;
      }
    };
    const onTouchMove = (e: TouchEvent) => {
      const touch = e.touches[0];
      if (!pulling || !touch) return;
      const dy = touch.clientY - startY;
      if (dy > 90) {
        pulling = false;
        window.location.reload();
      }
    };
    const onTouchEnd = () => {
      pulling = false;
    };

    document.addEventListener("touchstart", onTouchStart, { passive: true });
    document.addEventListener("touchmove", onTouchMove, { passive: true });
    document.addEventListener("touchend", onTouchEnd, { passive: true });
    return () => {
      document.removeEventListener("touchstart", onTouchStart);
      document.removeEventListener("touchmove", onTouchMove);
      document.removeEventListener("touchend", onTouchEnd);
    };
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      <GlobalLoadingBar />
      <Nav current={route} />
      {/* Top padding tracks the nav row + safe-area inset on mobile/desktop. */}
      <div
        className="pt-14 md:pt-12"
        style={{ paddingTop: "calc(env(safe-area-inset-top) + 3.5rem)" }}
      >
        {route === "chart" ? (
          (() => {
            const params = parseChartParams();
            return (
              <ChartPage
                asset={params.asset}
                aroundRunId={params.aroundRunId}
                initialSynthesisId={params.initialSynthesisId}
              />
            );
          })()
        ) : route === "dashboard" ? (
          <DashboardPage />
        ) : route === "news" ? (
          <NewsPage />
        ) : route === "signals" ? (
          <SignalsPage />
        ) : route === "trades" ? (
          <TradesPage />
        ) : route === "tickers" ? (
          <TickersPage />
        ) : route === "epics" ? (
          <EpicsPage />
        ) : route === "runs" ? (
          <RunsPage />
        ) : route === "reports" ? (
          <ReportsPage />
        ) : route === "chat" ? (
          <ChatPage />
        ) : route === "ai" ? (
          <AiPage />
        ) : route === "account" ? (
          <AccountPage />
        ) : route === "logs" ? (
          <LogsPage />
        ) : route === "docker" ? (
          <DockerLogsPage />
        ) : route === "settings" ? (
          <SettingsPage />
        ) : route === "health" ? (
          <HealthPage />
        ) : (
          <DashboardPage />
        )}
      </div>
    </QueryClientProvider>
  );
}

export default App;
