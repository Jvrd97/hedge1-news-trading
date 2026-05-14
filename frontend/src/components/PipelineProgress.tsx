import type { PipelineProgress as Progress } from "@/api/signals";

const PHASE_LABEL: Record<Progress["phase"], string> = {
  idle: "Idle",
  fetching_news: "Fetching news from GDELT…",
  analyzing: "Analyzing news (Qwen filter → GPT-4o)…",
  done: "Completed",
  failed: "Failed",
};

interface PipelineProgressProps {
  progress: Progress;
}

export function PipelineProgress({ progress }: PipelineProgressProps) {
  const { phase, done, total, running, error, signals_created } = progress;

  // Don't render anything for a never-run pipeline.
  if (phase === "idle") return null;

  const pct = total > 0 ? Math.round((done / total) * 100) : running ? 0 : 100;
  const barColor =
    phase === "failed"
      ? "bg-destructive"
      : phase === "done"
        ? "bg-emerald-500"
        : "bg-primary";

  return (
    <div className="rounded-md border border-border bg-card/50 p-4 space-y-2">
      <div className="flex items-center justify-between text-sm">
        <span className="font-medium">{PHASE_LABEL[phase]}</span>
        <span className="font-mono text-muted-foreground">
          {phase === "analyzing" ? `${done}/${total}` : ""}
          {signals_created > 0 ? `  ·  ${signals_created} signals` : ""}
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={`h-full transition-all duration-300 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      {error ? (
        <p className="text-xs text-destructive font-mono break-all">{error}</p>
      ) : null}
    </div>
  );
}
