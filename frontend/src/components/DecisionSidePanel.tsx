import { useState } from "react";

import {
  useChartDecisionQuery,
  type ChartChainClassification,
  type ChartChainNews,
} from "@/api/chart";
import { Badge } from "@/components/ui/badge";
import { ConsiliumTranscript } from "@/components/ConsiliumTranscript";
import { ConsiliumVerdicts } from "@/components/ConsiliumVerdicts";
import { PromptBlock } from "@/components/PromptBlock";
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
  /** Copy shown in the empty state. Defaults to the chart-marker phrasing;
   * the runs view overrides it to reference synthesis rows. */
  emptyHint?: string;
}

function CollapsibleSection({
  title,
  defaultOpen,
  children,
}: {
  title: string;
  defaultOpen?: boolean;
  children: React.ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen ?? false);
  return (
    <section>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between text-xs uppercase tracking-wide text-muted-foreground mb-1 hover:text-foreground"
      >
        <span>{title}</span>
        <span className="font-mono">{open ? "▾" : "▸"}</span>
      </button>
      {open ? <div className="text-sm">{children}</div> : null}
    </section>
  );
}

function NewsList({ items }: { items: ChartChainNews[] }) {
  if (items.length === 0) {
    return <p className="text-xs text-muted-foreground">No news in the chain.</p>;
  }
  return (
    <ul className="space-y-2">
      {items.map((n) => (
        <li key={n.id} className="text-xs">
          <a
            href={n.url}
            target="_blank"
            rel="noopener noreferrer"
            className="text-foreground hover:underline line-clamp-2"
          >
            {n.title || n.url}
          </a>
          <div className="text-muted-foreground font-mono mt-0.5">
            {n.source} · {formatUtc(n.published_at)}
          </div>
        </li>
      ))}
    </ul>
  );
}

function ClassificationsList({ items }: { items: ChartChainClassification[] }) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const toggle = (id: number) =>
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  if (items.length === 0) {
    return (
      <p className="text-xs text-muted-foreground">No classifications recorded.</p>
    );
  }
  return (
    <ul className="space-y-2">
      {items.map((c) => (
        <li key={c.id} className="text-xs">
          <button
            type="button"
            onClick={() => toggle(c.id)}
            className="w-full flex items-center justify-between gap-2 hover:text-foreground"
          >
            <span className="font-mono text-muted-foreground">
              news #{c.news_id}
            </span>
            <Badge variant={c.direction === null ? "secondary" : "success"}>
              {c.asset ?? "—"} {c.direction ?? "NONE"}
            </Badge>
            <span className="font-mono text-muted-foreground">
              {c.confidence === null ? "—" : Number(c.confidence).toFixed(2)}
            </span>
          </button>
          {expanded.has(c.id) ? (
            <div className="mt-1 space-y-2">
              <pre className="text-[10px] font-mono bg-background/60 rounded border border-border p-2 overflow-x-auto">
                {JSON.stringify(c.raw_response, null, 2)}
              </pre>
              <PromptBlock prompt={c.prompt_text} />
            </div>
          ) : null}
        </li>
      ))}
    </ul>
  );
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
  emptyHint,
}: DecisionSidePanelProps) {
  const { data, isLoading, isError, error } = useChartDecisionQuery(synthesisId);

  if (synthesisId === null) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Decision detail</CardTitle>
          <CardDescription>
            {emptyHint ??
              "Click an entry or exit marker to inspect the LLM's reasoning and the resulting trade outcome."}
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

  const {
    synthesis,
    trade,
    news,
    classifications,
    consilium_turns: consiliumTurns,
    consilium_verdicts: consiliumVerdicts,
    aggregated_decision: aggregatedDecision,
  } = data;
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
        {synthesis.degraded ? (
          <Badge variant="secondary" className="self-start mt-1">
            degraded
            {synthesis.degraded_reason
              ? ` · ${synthesis.degraded_reason}`
              : ""}
          </Badge>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <CollapsibleSection title={`News (${news.length})`} defaultOpen={false}>
          <NewsList items={news} />
        </CollapsibleSection>
        <CollapsibleSection
          title={`Classifications (${classifications.length})`}
          defaultOpen={false}
        >
          <ClassificationsList items={classifications} />
        </CollapsibleSection>
        {consiliumVerdicts.length > 0 ? (
          <section>
            <div className="text-xs uppercase tracking-wide text-muted-foreground mb-1">
              Consilium verdicts
            </div>
            <ConsiliumVerdicts
              verdicts={consiliumVerdicts}
              aggregated={aggregatedDecision}
            />
          </section>
        ) : null}
        <CollapsibleSection
          title={`Consilium transcript (${consiliumTurns.length})`}
          defaultOpen={false}
        >
          <ConsiliumTranscript
            turns={consiliumTurns}
            verdicts={consiliumVerdicts}
          />
        </CollapsibleSection>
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
          <div className="mt-2">
            <PromptBlock prompt={synthesis.prompt_text} />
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
