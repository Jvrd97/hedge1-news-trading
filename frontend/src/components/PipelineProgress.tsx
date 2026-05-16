import { Fragment, useEffect, useState } from "react";

import type {
  PipelineFeedItem,
  PipelinePhase,
  PipelineProgress as Progress,
  PipelineSynthSignal,
} from "@/api/signals";

const PHASE_LABEL: Record<Progress["phase"], string> = {
  idle: "Idle",
  fetching_news: "Fetching news…",
  analyzing: "Analyzing news (Qwen filter → GPT-4o)…",
  synthesizing: "Synthesizing signals (GPT-5.5)…",
  done: "Completed",
  failed: "Failed",
};

// Ordered list of pipeline phases for the stepper. `idle` and `failed` are
// rendered states, not steps — they don't appear here.
const STEPS: { id: PipelinePhase; label: string }[] = [
  { id: "fetching_news", label: "Fetch" },
  { id: "analyzing", label: "Analyze" },
  { id: "synthesizing", label: "Synth" },
  { id: "done", label: "Done" },
];

type StepStatus = "pending" | "active" | "completed" | "failed";

function stepStatus(
  step: PipelinePhase,
  current: PipelinePhase,
): StepStatus {
  if (current === "failed") {
    // Everything up to the failed phase counts as completed; the failed phase
    // itself is rendered as failed on the stepper. We can't know which step
    // failed precisely from the snapshot, so we mark the last non-done step
    // (synth) as failed if the run ended in failure.
    if (step === "done") return "pending";
    return "failed";
  }
  const order = STEPS.map((s) => s.id);
  const stepIdx = order.indexOf(step);
  const currentIdx = order.indexOf(current);
  if (currentIdx < 0) return "pending";
  if (stepIdx < currentIdx) return "completed";
  if (stepIdx === currentIdx) return "active";
  return "pending";
}

function formatDuration(seconds: number): string {
  if (seconds < 1) return `${Math.round(seconds * 1000)}ms`;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds - m * 60);
  return `${m}m${s.toString().padStart(2, "0")}s`;
}

function useLiveSeconds(startedAt: string | undefined, active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active) return;
    const id = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(id);
  }, [active]);
  if (!startedAt) return 0;
  return Math.max(0, (now - new Date(startedAt).getTime()) / 1000);
}

function StepNode({
  status,
  label,
  duration,
}: {
  status: StepStatus;
  label: string;
  duration: string | null;
}) {
  const circleBase =
    "flex h-6 w-6 items-center justify-center rounded-full border text-[10px] font-semibold";
  const circleClass =
    status === "completed"
      ? `${circleBase} border-emerald-500 bg-emerald-500/10 text-emerald-500`
      : status === "active"
        ? `${circleBase} border-primary bg-primary/10 text-primary animate-pulse`
        : status === "failed"
          ? `${circleBase} border-destructive bg-destructive/10 text-destructive`
          : `${circleBase} border-border bg-card text-muted-foreground`;
  const labelClass =
    status === "active"
      ? "text-foreground"
      : status === "completed"
        ? "text-emerald-500"
        : status === "failed"
          ? "text-destructive"
          : "text-muted-foreground";
  return (
    <div className="flex shrink-0 flex-col items-center gap-1">
      <div className={circleClass}>
        {status === "completed" ? "✓" : status === "failed" ? "✕" : ""}
      </div>
      <div className={`text-[11px] font-medium ${labelClass}`}>{label}</div>
      <div className="h-3 font-mono text-[10px] text-muted-foreground">
        {duration ?? ""}
      </div>
    </div>
  );
}

function StepConnector({ filled }: { filled: boolean }) {
  return (
    <div className="mt-3 h-[2px] min-w-[24px] flex-1 rounded-full bg-border">
      {filled ? <div className="h-full rounded-full bg-emerald-500" /> : null}
    </div>
  );
}

function Stepper({ progress }: { progress: Progress }) {
  const phaseDurations = progress.phase_durations ?? {};
  const phaseStarts = progress.phase_started_at ?? {};
  const activePhase = progress.phase;
  const activeStartedAt = phaseStarts[activePhase];
  const livePhaseActive = progress.running && activePhase !== "idle";
  const liveSeconds = useLiveSeconds(activeStartedAt, livePhaseActive);

  return (
    <div className="flex items-start">
      {STEPS.map((step, idx) => {
        const status = stepStatus(step.id, activePhase);
        const completedSeconds = phaseDurations[step.id];
        let duration: string | null = null;
        if (status === "completed" && completedSeconds !== undefined) {
          duration = formatDuration(completedSeconds);
        } else if (status === "active" && livePhaseActive) {
          duration = formatDuration(liveSeconds);
        }
        return (
          <Fragment key={step.id}>
            <StepNode
              status={status}
              label={step.label}
              duration={duration}
            />
            {idx < STEPS.length - 1 ? (
              <StepConnector filled={status === "completed"} />
            ) : null}
          </Fragment>
        );
      })}
    </div>
  );
}

function resultClass(result: string | null): string {
  if (result === null) return "text-muted-foreground";
  if (result.startsWith("BUY")) return "text-emerald-500";
  if (result.startsWith("SELL")) return "text-destructive";
  return "text-muted-foreground";
}

function FeedRow({
  item,
  inFlight,
}: {
  item: PipelineFeedItem;
  inFlight: boolean;
}) {
  return (
    <div className="flex items-start justify-between gap-3 py-1.5 text-xs">
      <div className="min-w-0">
        <p className="truncate font-medium">{item.title}</p>
        <p className="truncate text-muted-foreground">{item.snippet}</p>
      </div>
      <div className="flex shrink-0 items-center gap-2 font-mono">
        {item.asset ? (
          <span className="rounded border border-border bg-muted/40 px-1.5 py-0.5 text-[10px] uppercase text-muted-foreground">
            {item.asset}
          </span>
        ) : null}
        <span className={resultClass(item.result)}>
          {inFlight ? "analyzing…" : item.result}
        </span>
      </div>
    </div>
  );
}

interface PipelineProgressProps {
  progress: Progress;
}

function synthDirClass(direction: PipelineSynthSignal["direction"]): string {
  return direction === "BUY" ? "text-emerald-500" : "text-destructive";
}

const SYNTH_STATUS_LABEL: Record<PipelineSynthSignal["status"], string> = {
  pending: "pending",
  executed: "executed",
  skipped_active: "skipped (active)",
  skipped_other: "skipped",
};

function synthStatusClass(status: PipelineSynthSignal["status"]): string {
  if (status === "executed") return "text-emerald-500";
  if (status === "skipped_active") return "text-amber-500";
  if (status === "skipped_other") return "text-muted-foreground";
  return "text-muted-foreground";
}

export function PipelineProgress({ progress }: PipelineProgressProps) {
  const { phase, done, total, running, error, signals_created } = progress;
  // `current` / `feed` / `synth_signals` are absent until the backend carrying
  // the live-feed DTO is deployed — tolerate the older shape rather than
  // crashing the page.
  const current = progress.current ?? null;
  const feed = progress.feed ?? [];
  const synthSignals = progress.synth_signals ?? [];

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
    <div className="rounded-md border border-border bg-card/50 p-4 space-y-3">
      <Stepper progress={progress} />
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
      {current || feed.length > 0 ? (
        <div className="divide-y divide-border border-t border-border pt-1">
          {current ? <FeedRow item={current} inFlight /> : null}
          {feed.map((item) => (
            <FeedRow key={item.news_id} item={item} inFlight={false} />
          ))}
        </div>
      ) : null}
      {synthSignals.length > 0 ? (
        <div className="flex flex-wrap gap-2 border-t border-border pt-2 text-xs">
          <span className="text-muted-foreground">Synth:</span>
          {synthSignals.map((s, idx) => (
            <span
              key={`${s.asset}-${idx}`}
              className="flex items-center gap-1 rounded border border-border bg-muted/40 px-1.5 py-0.5 font-mono"
            >
              <span className="uppercase text-muted-foreground">{s.asset}</span>
              <span className={synthDirClass(s.direction)}>
                {s.direction} {s.confidence.toFixed(2)}
              </span>
              <span className="text-muted-foreground">·</span>
              <span className={synthStatusClass(s.status)}>
                {SYNTH_STATUS_LABEL[s.status]}
              </span>
            </span>
          ))}
        </div>
      ) : null}
    </div>
  );
}
