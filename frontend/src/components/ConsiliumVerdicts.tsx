import type {
  ChartAggregatedDecision,
  ChartConsiliumVerdict,
} from "@/api/chart";
import { Badge } from "@/components/ui/badge";

interface ConsiliumVerdictsProps {
  verdicts: ChartConsiliumVerdict[];
  aggregated: ChartAggregatedDecision | null;
}

const AGENT_LABEL: Record<string, string> = {
  GPT: "GPT (coordinator)",
  DEEPSEEK: "DeepSeek (analyst)",
  GEMINI: "Gemini (critic)",
};

function directionVariant(
  direction: string | null,
): "secondary" | "success" | "destructive" {
  if (direction === "BUY") return "success";
  if (direction === "SELL") return "destructive";
  return "secondary";
}

/**
 * Renders the three structured verdicts as cards plus the aggregated decision
 * (consilium-04). The aggregated direction sits above the trio; a veto case is
 * called out with a destructive badge, and the agents that formed the majority
 * are highlighted.
 */
export function ConsiliumVerdicts({
  verdicts,
  aggregated,
}: ConsiliumVerdictsProps) {
  if (verdicts.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">No verdicts recorded.</p>
    );
  }
  const majority = new Set(aggregated?.majority_agents ?? []);
  return (
    <div className="space-y-3">
      {aggregated ? (
        <div className="flex items-center justify-between rounded border border-border bg-background/60 px-2 py-1.5">
          <span className="text-xs uppercase tracking-wide text-muted-foreground">
            Aggregated
          </span>
          <div className="flex items-center gap-2">
            {aggregated.has_veto ? (
              <Badge variant="destructive">VETO</Badge>
            ) : null}
            <Badge variant={directionVariant(aggregated.direction)}>
              {aggregated.direction ?? "NONE"}
            </Badge>
            <span className="font-mono text-xs">
              {aggregated.confidence ?? "—"}
            </span>
          </div>
        </div>
      ) : null}
      <ul className="space-y-2">
        {verdicts.map((v) => {
          const inMajority = majority.has(v.agent);
          return (
            <li
              key={v.agent}
              className={`rounded border px-2 py-1.5 ${
                inMajority ? "border-primary" : "border-border"
              }`}
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium">
                  {AGENT_LABEL[v.agent] ?? v.agent}
                </span>
                <div className="flex items-center gap-2">
                  {v.has_veto ? (
                    <Badge variant="destructive">veto</Badge>
                  ) : null}
                  <Badge variant={directionVariant(v.direction)}>
                    {v.direction ?? "NONE"}
                  </Badge>
                  <span className="font-mono text-xs text-muted-foreground">
                    {v.confidence ?? "—"}
                  </span>
                </div>
              </div>
              {v.rationale ? (
                <p className="mt-1 text-xs italic text-foreground/80 whitespace-pre-wrap">
                  {v.rationale}
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
