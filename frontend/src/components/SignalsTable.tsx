import { useState } from "react";

import type { SignalItem } from "@/api/signals";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

import { ConfidenceBar } from "./ConfidenceBar";
import { DirectionBadge } from "./DirectionBadge";

interface SignalsTableProps {
  items: SignalItem[];
}

function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function SignalsTable({ items }: SignalsTableProps) {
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

  if (items.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No signals yet. Run{" "}
        <code className="font-mono">hedge1-cli hourly-chain</code> after news
        ingestion.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-36">Created</TableHead>
          <TableHead className="w-20">Asset</TableHead>
          <TableHead className="w-20">Direction</TableHead>
          <TableHead className="w-32">Confidence</TableHead>
          <TableHead>News / Reasoning</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow
            key={item.id}
            className="cursor-pointer"
            onClick={() => toggle(item.id)}
          >
            <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
              {formatDate(item.created_at)}
            </TableCell>
            <TableCell className="text-xs font-medium">{item.asset}</TableCell>
            <TableCell>
              <DirectionBadge direction={item.direction} />
              {item.clamped && (
                <span className="ml-1 text-xs text-yellow-500" title="Values were clamped">
                  ⚠
                </span>
              )}
            </TableCell>
            <TableCell>
              <ConfidenceBar value={item.confidence} />
            </TableCell>
            <TableCell>
              <a
                href={item.news_url}
                target="_blank"
                rel="noopener noreferrer"
                className="text-xs text-muted-foreground hover:text-foreground hover:underline line-clamp-1"
                onClick={(e) => e.stopPropagation()}
              >
                {item.news_title || item.news_url}
              </a>
              <p
                className={`text-xs mt-1 ${
                  expanded.has(item.id) ? "text-foreground" : "text-muted-foreground line-clamp-1"
                }`}
              >
                {item.reasoning}
              </p>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
