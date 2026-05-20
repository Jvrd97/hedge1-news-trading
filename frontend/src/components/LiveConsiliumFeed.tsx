import { useEffect, useRef } from "react";

import type {
  PipelineConsiliumTurn,
  PipelineConsiliumVerdict,
} from "@/api/signals";

interface LiveConsiliumFeedProps {
  turns: PipelineConsiliumTurn[];
  verdicts: PipelineConsiliumVerdict[];
}

interface AgentTone {
  border: string;
  badge: string;
  label: string;
}

const AGENT_TONES: Record<string, AgentTone> = {
  COORDINATOR: {
    border: "border-blue-500",
    badge: "bg-blue-500/15 text-blue-300",
    label: "Coordinator",
  },
  ANALYST: {
    border: "border-purple-500",
    badge: "bg-purple-500/15 text-purple-300",
    label: "Analyst",
  },
  CRITIC: {
    border: "border-amber-500",
    badge: "bg-amber-500/15 text-amber-300",
    label: "Critic",
  },
};

function toneFor(agent: string): AgentTone {
  return (
    AGENT_TONES[agent] ?? {
      border: "border-muted",
      badge: "bg-muted/30 text-muted-foreground",
      label: agent,
    }
  );
}

function groupByAsset(
  turns: PipelineConsiliumTurn[],
): Map<string, PipelineConsiliumTurn[]> {
  const grouped = new Map<string, PipelineConsiliumTurn[]>();
  for (const turn of turns) {
    const bucket = grouped.get(turn.asset);
    if (bucket) bucket.push(turn);
    else grouped.set(turn.asset, [turn]);
  }
  return grouped;
}

/**
 * Live consilium transcript (consilium-07): renders chat turns streamed into
 * the orchestrator progress snapshot while a tick is synthesizing, grouped by
 * asset, agent-toned, auto-scrolling to the newest turn. Once the tick
 * finishes the persisted DecisionSidePanel is the source of truth, so callers
 * mount this only while `running`.
 */
export function LiveConsiliumFeed({ turns, verdicts }: LiveConsiliumFeedProps) {
  const tailRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    tailRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  if (turns.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">
        Consilium has not started this tick.
      </p>
    );
  }

  const verdictsByAsset = new Map<string, PipelineConsiliumVerdict[]>();
  for (const v of verdicts) {
    const bucket = verdictsByAsset.get(v.asset);
    if (bucket) bucket.push(v);
    else verdictsByAsset.set(v.asset, [v]);
  }

  return (
    <section className="space-y-3">
      <div className="text-xs uppercase tracking-wide text-muted-foreground">
        Live consilium ({turns.length})
      </div>
      <div className="max-h-80 space-y-4 overflow-y-auto pr-1">
        {[...groupByAsset(turns).entries()].map(([asset, assetTurns]) => {
          const assetVerdicts = verdictsByAsset.get(asset) ?? [];
          return (
            <div key={asset} className="space-y-2">
              <div className="flex items-center gap-2 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                <span>{asset}</span>
                {assetVerdicts.map((v) => {
                  const tone = toneFor(v.agent);
                  return (
                    <span
                      key={`${v.agent}-verdict`}
                      className={`rounded px-1.5 py-0.5 font-mono ${tone.badge}`}
                      title={`${tone.label} verdict`}
                    >
                      {v.direction ?? "NONE"}
                      {v.has_veto ? " · VETO" : ""}
                    </span>
                  );
                })}
              </div>
              <ol className="space-y-2">
                {assetTurns.map((t) => {
                  const tone = toneFor(t.agent);
                  return (
                    <li
                      key={`${t.asset}-${t.agent}-${t.turn_idx}`}
                      className={`border-l-2 pl-2 text-xs ${tone.border}`}
                    >
                      <div className="flex items-center gap-2 font-mono text-muted-foreground">
                        <span>#{t.turn_idx}</span>
                        <span className={`rounded px-1.5 py-0.5 ${tone.badge}`}>
                          {tone.label}
                        </span>
                        <span>· {t.role}</span>
                      </div>
                      <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-foreground/80">
                        {t.content}
                      </pre>
                    </li>
                  );
                })}
              </ol>
            </div>
          );
        })}
        <div ref={tailRef} />
      </div>
    </section>
  );
}
