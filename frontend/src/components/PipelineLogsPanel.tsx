import { useEffect, useMemo, useRef, useState } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { useLogsQuery, type LogEntry, type LogLevel } from "@/api/logs";

type Category =
  | "news"
  | "qwen"
  | "openai"
  | "analysis"
  | "orchestrator"
  | "execution"
  | "risk"
  | "portfolio"
  | "prices"
  | "scheduler"
  | "other";

interface CategoryStyle {
  label: string;
  /** Left-border colour applied to the row. */
  border: string;
  /** Logger-name tag colour (chip). */
  tag: string;
}

const CATEGORY_STYLES: Record<Category, CategoryStyle> = {
  // News ingestion — sky blue.
  news: { label: "news", border: "border-l-sky-500", tag: "bg-sky-950 text-sky-300" },
  // AI providers — green spectrum so they're visually adjacent.
  qwen: { label: "qwen", border: "border-l-teal-400", tag: "bg-teal-950 text-teal-300" },
  openai: {
    label: "openai",
    border: "border-l-emerald-400",
    tag: "bg-emerald-950 text-emerald-300",
  },
  analysis: {
    label: "analysis",
    border: "border-l-green-500",
    tag: "bg-green-950 text-green-300",
  },
  // Pipeline orchestration — purple.
  orchestrator: {
    label: "orchestrator",
    border: "border-l-purple-500",
    tag: "bg-purple-950 text-purple-300",
  },
  // Execution / risk — warm tones (money moves).
  execution: {
    label: "execution",
    border: "border-l-orange-500",
    tag: "bg-orange-950 text-orange-300",
  },
  risk: { label: "risk", border: "border-l-yellow-500", tag: "bg-yellow-950 text-yellow-300" },
  portfolio: {
    label: "portfolio",
    border: "border-l-pink-500",
    tag: "bg-pink-950 text-pink-300",
  },
  // Supporting subsystems — muted.
  prices: { label: "prices", border: "border-l-cyan-700", tag: "bg-cyan-950 text-cyan-300" },
  scheduler: {
    label: "scheduler",
    border: "border-l-zinc-500",
    tag: "bg-zinc-800 text-zinc-300",
  },
  other: { label: "other", border: "border-l-zinc-700", tag: "bg-zinc-900 text-zinc-400" },
};

// Default-on categories shown on the Signals page. Supporting subsystems
// (prices, scheduler, other) are hidden by default to keep the panel focused
// on the actual analysis pipeline.
const PIPELINE_CATEGORIES: ReadonlyArray<Category> = [
  "news",
  "qwen",
  "openai",
  "analysis",
  "orchestrator",
  "execution",
  "risk",
  "portfolio",
];

function classify(logger: string): Category {
  // Order matters: more specific (qwen/openai adapters) before the generic
  // `analysis` prefix.
  if (logger.includes("analysis.adapters.qwen") || logger.endsWith(".qwen")) return "qwen";
  if (logger.includes("analysis.adapters.openai") || logger.endsWith(".openai")) return "openai";
  if (logger.startsWith("src.news") || logger.includes(".news.")) return "news";
  if (logger.startsWith("src.analysis") || logger.includes(".analysis.")) return "analysis";
  if (logger.startsWith("src.orchestrator") || logger.includes(".orchestrator."))
    return "orchestrator";
  if (logger.startsWith("src.execution") || logger.includes(".execution.")) return "execution";
  if (logger.startsWith("src.risk") || logger.includes(".risk.")) return "risk";
  if (logger.startsWith("src.portfolio") || logger.includes(".portfolio.")) return "portfolio";
  if (logger.startsWith("src.prices") || logger.includes(".prices.")) return "prices";
  if (logger.startsWith("src.scheduler") || logger.includes(".scheduler.")) return "scheduler";
  return "other";
}

const LEVEL_TEXT: Record<LogLevel, string> = {
  DEBUG: "text-muted-foreground",
  INFO: "text-foreground",
  WARNING: "text-yellow-300",
  ERROR: "text-red-400",
  CRITICAL: "text-red-500 font-bold",
};

function formatTimestamp(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleTimeString("en-GB", { hour12: false });
}

function shortLogger(logger: string): string {
  // `src.analysis.adapters.qwen` → `analysis.adapters.qwen`
  return logger.replace(/^src\./, "");
}

function LogRow({ entry, category }: { entry: LogEntry; category: Category }) {
  const style = CATEGORY_STYLES[category];
  const extrasKeys = Object.keys(entry.extras).filter((k) => k !== "color_message");
  return (
    <div
      className={[
        "font-mono text-xs leading-snug py-1 pl-2 border-l-4 border-b border-border/30",
        style.border,
      ].join(" ")}
    >
      <div className="flex items-center gap-2">
        <span className="text-muted-foreground">{formatTimestamp(entry.timestamp)}</span>
        <span className={["px-1.5 rounded text-[10px] tracking-wide", style.tag].join(" ")}>
          {style.label}
        </span>
        {entry.level === "ERROR" || entry.level === "CRITICAL" || entry.level === "WARNING" ? (
          <Badge
            variant={entry.level === "WARNING" ? "outline" : "destructive"}
            className="text-[10px]"
          >
            {entry.level}
          </Badge>
        ) : null}
        <span className="text-muted-foreground truncate text-[10px]">
          {shortLogger(entry.logger)}
        </span>
      </div>
      <div className={["break-words mt-0.5", LEVEL_TEXT[entry.level]].join(" ")}>
        {entry.message}
        {extrasKeys.length > 0 ? (
          <span className="text-muted-foreground ml-2">
            {extrasKeys.map((k) => `${k}=${JSON.stringify(entry.extras[k])}`).join(" ")}
          </span>
        ) : null}
      </div>
    </div>
  );
}

export function PipelineLogsPanel() {
  const [level, setLevel] = useState<LogLevel>("INFO");
  const [showAll, setShowAll] = useState(false);
  const [autoscroll, setAutoscroll] = useState(true);
  const { data, isLoading, isError } = useLogsQuery({ level, limit: 300 });
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const allowed = useMemo(() => new Set<Category>(PIPELINE_CATEGORIES), []);

  const filtered = useMemo(() => {
    const rows = (data ?? []).map((entry) => ({ entry, category: classify(entry.logger) }));
    return showAll ? rows : rows.filter((r) => allowed.has(r.category));
  }, [data, showAll, allowed]);

  useEffect(() => {
    if (autoscroll) bottomRef.current?.scrollIntoView({ block: "end" });
  }, [filtered, autoscroll]);

  return (
    <Card className="h-full flex flex-col">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-base">Pipeline logs</CardTitle>
          {isLoading ? (
            <Badge variant="secondary">loading…</Badge>
          ) : isError ? (
            <Badge variant="destructive">error</Badge>
          ) : (
            <Badge variant="success">{filtered.length}</Badge>
          )}
        </div>
        <CardDescription className="text-xs">
          Live tail · color-coded by source · refresh 3 s
        </CardDescription>
        <div className="flex flex-wrap items-center gap-2 pt-2">
          {(["DEBUG", "INFO", "WARNING", "ERROR"] as const).map((lvl) => (
            <Button
              key={lvl}
              size="sm"
              variant={level === lvl ? "default" : "outline"}
              onClick={() => setLevel(lvl)}
              className="h-6 text-[10px] px-2"
            >
              {lvl}
            </Button>
          ))}
          <Button
            size="sm"
            variant={showAll ? "default" : "outline"}
            onClick={() => setShowAll((s) => !s)}
            className="h-6 text-[10px] px-2"
            title="Include prices/scheduler/other loggers"
          >
            {showAll ? "All sources" : "Pipeline only"}
          </Button>
          <Button
            size="sm"
            variant={autoscroll ? "default" : "outline"}
            onClick={() => setAutoscroll((s) => !s)}
            className="h-6 text-[10px] px-2"
          >
            {autoscroll ? "Autoscroll on" : "Autoscroll off"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="flex-1 overflow-y-auto p-0">
        <div className="px-2">
          {filtered.length === 0 && !isLoading ? (
            <p className="text-muted-foreground text-xs p-3">
              No logs match the current filter. Trigger the pipeline or lower the level.
            </p>
          ) : null}
          {filtered.map((row, i) => (
            <LogRow key={`${row.entry.timestamp}-${i}`} entry={row.entry} category={row.category} />
          ))}
          <div ref={bottomRef} />
        </div>
      </CardContent>
    </Card>
  );
}
