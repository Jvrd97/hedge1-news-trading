import { useChartDecisionQuery } from "@/api/chart";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

interface SlippageContext {
  /** Original LLM estimate from `signals.entry_price_estimate`. */
  estimate: string;
  /** Actual entry price from the executed trade. */
  fill: string;
}

interface DecisionSidePanelProps {
  synthesisId: number | null;
  /** Optional slippage info for the currently selected marker — when
   * present, the side panel shows estimate vs fill + numeric delta. */
  slippage?: SlippageContext | null;
}

function formatSlippage(estimateStr: string, fillStr: string): string {
  const delta = Number(fillStr) - Number(estimateStr);
  if (!Number.isFinite(delta)) return "—";
  const sign = delta >= 0 ? "+" : "";
  return `${sign}${delta.toFixed(4)}`;
}

function formatUtc(iso: string): string {
  return new Date(iso)
    .toLocaleString(undefined, {
      timeZone: "UTC",
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    })
    .concat(" UTC");
}

export function DecisionSidePanel({
  synthesisId,
  slippage,
}: DecisionSidePanelProps) {
  const { data, isLoading, isError, error } = useChartDecisionQuery(synthesisId);

  if (synthesisId === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Decision detail</CardTitle>
          <CardDescription>
            Click an entry or exit marker to inspect the LLM&apos;s reasoning
            and the resulting trade outcome.
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  if (isLoading) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Decision detail</CardTitle>
          <CardDescription>Loading…</CardDescription>
        </CardHeader>
      </Card>
    );
  }

  if (isError || !data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Decision detail</CardTitle>
          <CardDescription className="text-red-400">
            {error instanceof Error ? error.message : "Failed to load decision."}
          </CardDescription>
        </CardHeader>
      </Card>
    );
  }

  const { synthesis, trade } = data;
  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between gap-2">
          <CardTitle className="text-base">
            Synthesis #{synthesis.synthesis_id}
          </CardTitle>
          <Badge variant={synthesis.direction === null ? "secondary" : "success"}>
            {synthesis.direction ?? "NONE"}
          </Badge>
        </div>
        <CardDescription className="font-mono text-xs">
          {synthesis.asset} · {synthesis.model} · {formatUtc(synthesis.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <section>
          <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
            Synthesis
          </div>
          <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-xs">
            <span className="text-muted-foreground">confidence</span>
            <span>{synthesis.confidence ?? "—"}</span>
            <span className="text-muted-foreground">TP price</span>
            <span>{synthesis.take_profit_price ?? "—"}</span>
            <span className="text-muted-foreground">SL price</span>
            <span>{synthesis.stop_loss_price ?? "—"}</span>
            <span className="text-muted-foreground">TP %</span>
            <span>{synthesis.take_profit_pct ?? "—"}</span>
            <span className="text-muted-foreground">SL %</span>
            <span>{synthesis.stop_loss_pct ?? "—"}</span>
            <span className="text-muted-foreground">entry est.</span>
            <span>{synthesis.entry_price_estimate ?? "—"}</span>
          </div>
        </section>
        {synthesis.rationale !== null && synthesis.rationale.length > 0 ? (
          <section>
            <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
              Rationale
            </div>
            <p className="text-xs italic text-foreground/80 whitespace-pre-wrap">
              {synthesis.rationale}
            </p>
          </section>
        ) : null}
        {synthesis.reasoning !== null && synthesis.reasoning.length > 0 ? (
          <section>
            <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
              Signal reasoning
            </div>
            <p className="text-xs italic text-foreground/80 whitespace-pre-wrap">
              {synthesis.reasoning}
            </p>
          </section>
        ) : null}
        <section>
          <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
            Trade outcome
          </div>
          {trade === null ? (
            <p className="text-xs text-muted-foreground">
              No trade executed for this synthesis.
            </p>
          ) : (
            <div className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 font-mono text-xs">
              <span className="text-muted-foreground">trade #</span>
              <span>{trade.trade_id}</span>
              <span className="text-muted-foreground">status</span>
              <span>{trade.status}</span>
              <span className="text-muted-foreground">direction</span>
              <span>{trade.direction}</span>
              <span className="text-muted-foreground">size</span>
              <span>{trade.size}</span>
              <span className="text-muted-foreground">entry</span>
              <span>{trade.entry_price}</span>
              <span className="text-muted-foreground">exit</span>
              <span>{trade.exit_price ?? "—"}</span>
              <span className="text-muted-foreground">closed at</span>
              <span>{trade.exit_ts === null ? "—" : formatUtc(trade.exit_ts)}</span>
              <span className="text-muted-foreground">P&amp;L</span>
              <span>{trade.pnl ?? "—"}</span>
              {slippage ? (
                <>
                  <span className="text-muted-foreground">est. entry</span>
                  <span>{slippage.estimate}</span>
                  <span className="text-muted-foreground">slippage</span>
                  <span>{formatSlippage(slippage.estimate, slippage.fill)}</span>
                </>
              ) : null}
            </div>
          )}
        </section>
      </CardContent>
    </Card>
  );
}
