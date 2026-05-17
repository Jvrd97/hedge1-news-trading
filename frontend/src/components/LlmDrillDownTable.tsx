import { Fragment, useState } from "react";

import type { LlmCallItem } from "@/api/llm";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface LlmDrillDownTableProps {
  calls: LlmCallItem[];
}

const DECISION_VARIANT: Record<
  string,
  "secondary" | "success" | "destructive" | "outline"
> = {
  relevant: "success",
  signal: "success",
  irrelevant: "outline",
  none: "outline",
  qwen_down_fail_closed: "destructive",
  filter_down_fail_closed: "destructive",
  openai_error: "destructive",
  budget_exceeded: "destructive",
};

// gpt-4o-mini is used exclusively as the ADR-0013 relevance-filter fallback
// (the strong signal call uses gpt-4o); flag those rows so a fallback run is
// obvious at a glance.
const FALLBACK_FILTER_MODEL = "gpt-4o-mini";

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

// The displayed confidence: qwen_confidence on Qwen rows, else the confidence
// field inside the GPT signal JSON.
function callConfidence(call: LlmCallItem): number | null {
  if (call.qwen_confidence !== null) return Number(call.qwen_confidence);
  const raw = call.raw_response?.confidence;
  return typeof raw === "number" ? raw : null;
}

function ExpandedRow({ call }: { call: LlmCallItem }) {
  const raw = call.raw_response;
  return (
    <TableRow>
      <TableCell colSpan={6} className="bg-card/40">
        {raw ? (
          <div className="space-y-3 py-2">
            <div className="grid grid-cols-[10em_1fr] gap-x-4 gap-y-1 text-xs">
              {Object.entries(raw).map(([key, value]) => (
                <div key={key} className="contents">
                  <span className="text-muted-foreground">{key}</span>
                  <span className="font-mono break-all">
                    {typeof value === "string" ? value : JSON.stringify(value)}
                  </span>
                </div>
              ))}
            </div>
            <pre className="text-xs font-mono bg-background/60 rounded border border-border p-2 overflow-x-auto">
              {JSON.stringify(raw, null, 2)}
            </pre>
          </div>
        ) : (
          <p className="text-xs text-muted-foreground py-2">
            No raw response captured for this call.
          </p>
        )}
      </TableCell>
    </TableRow>
  );
}

export function LlmDrillDownTable({ calls }: LlmDrillDownTableProps) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  const toggle = (id: number) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
  };

  if (calls.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No LLM calls in this window yet. Run{" "}
        <code className="font-mono">hedge1-cli hourly-chain</code>.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-40">Time</TableHead>
          <TableHead>News</TableHead>
          <TableHead className="w-28">Model</TableHead>
          <TableHead className="w-28">Decision</TableHead>
          <TableHead className="w-24">Confidence</TableHead>
          <TableHead className="w-32">Tokens / Cost</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {calls.map((call) => {
          const confidence = callConfidence(call);
          const tokens =
            call.prompt_tokens !== null || call.completion_tokens !== null
              ? `${call.prompt_tokens ?? 0}+${call.completion_tokens ?? 0}`
              : "—";
          return (
            <Fragment key={call.id}>
              <TableRow
                className="cursor-pointer"
                onClick={() => toggle(call.id)}
              >
                <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
                  {formatDate(call.created_at)}
                </TableCell>
                <TableCell>
                  <a
                    href={call.news_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs text-muted-foreground hover:text-foreground hover:underline line-clamp-1"
                    onClick={(e) => e.stopPropagation()}
                  >
                    {call.news_title || call.news_url}
                  </a>
                </TableCell>
                <TableCell className="text-xs font-mono">
                  <span className="flex items-center gap-1">
                    {call.model}
                    {call.model === FALLBACK_FILTER_MODEL ? (
                      <Badge variant="outline" className="text-[10px]">
                        fallback
                      </Badge>
                    ) : null}
                  </span>
                </TableCell>
                <TableCell>
                  <Badge variant={DECISION_VARIANT[call.decision] ?? "secondary"}>
                    {call.decision}
                  </Badge>
                </TableCell>
                <TableCell className="text-xs font-mono">
                  {confidence !== null ? confidence.toFixed(2) : "—"}
                </TableCell>
                <TableCell className="text-xs font-mono text-muted-foreground">
                  {tokens} · ${call.cost_usd}
                </TableCell>
              </TableRow>
              {expanded.has(call.id) ? <ExpandedRow call={call} /> : null}
            </Fragment>
          );
        })}
      </TableBody>
    </Table>
  );
}
