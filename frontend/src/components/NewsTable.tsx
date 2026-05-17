import { useState } from "react";

import type { NewsItem } from "@/api/news";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

interface NewsTableProps {
  items: NewsItem[];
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

/** Row expands on click to show the scraped full text — or an explicit
 *  "not fetched" marker if the scraper couldn't reach the article. */
function NewsRow({ item }: { item: NewsItem }) {
  const [expanded, setExpanded] = useState(false);
  // Treat `undefined` (old server response, no field) and `null` (scraper miss)
  // the same — both mean "no body to show".
  const hasText =
    typeof item.full_text === "string" && item.full_text.trim().length > 0;

  const toggle = () => setExpanded((v) => !v);
  const handleKey = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      toggle();
    }
  };

  return (
    <>
      <TableRow
        onClick={toggle}
        onKeyDown={handleKey}
        tabIndex={0}
        role="button"
        aria-expanded={expanded}
        aria-controls={`news-body-${item.id}`}
        className="cursor-pointer hover:bg-accent/40 focus:outline-none focus:bg-accent/40"
      >
        <TableCell className="text-xs text-muted-foreground font-mono select-none w-6">
          {expanded ? "▾" : "▸"}
        </TableCell>
        <TableCell className="hidden sm:table-cell font-mono text-xs text-muted-foreground whitespace-nowrap">
          {formatDate(item.published_at)}
        </TableCell>
        <TableCell className="hidden md:table-cell text-xs text-muted-foreground truncate max-w-[112px]">
          {item.source}
        </TableCell>
        <TableCell>
          <div className="space-y-1">
            <a
              href={item.url}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => e.stopPropagation()}
              className="hover:underline text-foreground line-clamp-2"
            >
              {item.title || item.url}
            </a>
            {item.snippet ? (
              <p className="text-xs text-muted-foreground line-clamp-2">
                {item.snippet}
              </p>
            ) : null}
            {/* On narrow viewports the Published + Source columns are
                hidden — surface those facts inline so a phone user still sees
                when/where each story came from. */}
            <div className="flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted-foreground sm:hidden">
              <span className="font-mono">{formatDate(item.published_at)}</span>
              {item.source ? <span>· {item.source}</span> : null}
            </div>
          </div>
        </TableCell>
        <TableCell className="hidden sm:table-cell w-24 whitespace-nowrap">
          <Badge
            variant={hasText ? "success" : "outline"}
            title={
              hasText
                ? `Scraped ${item.full_text!.length.toLocaleString()} chars`
                : "Scraper could not fetch article body"
            }
          >
            {hasText ? "scraped" : "no body"}
          </Badge>
        </TableCell>
        <TableCell className="w-20 sm:w-28 whitespace-nowrap">
          <label className="flex items-center gap-1.5 text-xs cursor-default">
            <input
              type="checkbox"
              checked={item.processed}
              readOnly
              aria-label={item.processed ? "Processed" : "Not processed"}
              className="accent-emerald-500 cursor-default"
              onClick={(e) => e.stopPropagation()}
            />
            <span className={item.processed ? "text-emerald-400" : "text-muted-foreground"}>
              {item.processed ? "done" : "pending"}
            </span>
          </label>
        </TableCell>
      </TableRow>
      {expanded ? (
        <TableRow
          id={`news-body-${item.id}`}
          className="bg-card/40 hover:bg-card/40"
        >
          <TableCell colSpan={6} className="p-4">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-3 text-[10px] uppercase tracking-wide text-muted-foreground">
                <span>id #{item.id}</span>
                <span>fetched {formatDate(item.fetched_at)}</span>
                <span>
                  full_text:{" "}
                  {hasText
                    ? `${item.full_text!.length.toLocaleString()} chars`
                    : "not fetched"}
                </span>
              </div>
              {hasText ? (
                <pre className="whitespace-pre-wrap break-words text-xs text-foreground/90 bg-background/60 border border-border rounded p-3 max-h-[60vh] overflow-auto font-sans leading-relaxed">
                  {item.full_text}
                </pre>
              ) : (
                <p className="text-xs text-muted-foreground italic">
                  No body was scraped for this article. The pipeline ran on
                  title + snippet only.
                </p>
              )}
            </div>
          </TableCell>
        </TableRow>
      ) : null}
    </>
  );
}

export function NewsTable({ items }: NewsTableProps) {
  if (items.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No news ingested yet. Run <code className="font-mono">hedge1-cli hourly-chain</code>.
      </p>
    );
  }

  const processedCount = items.filter((i) => i.processed).length;
  const scrapedCount = items.filter(
    (i) => typeof i.full_text === "string" && i.full_text.trim().length > 0,
  ).length;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <span>{items.length} articles</span>
        <span>·</span>
        <span>
          <span className="text-emerald-400">{processedCount}</span> processed
        </span>
        <span>·</span>
        <span>
          <span className="text-emerald-400">{scrapedCount}</span> with body
        </span>
        <span className="ml-auto text-[11px]">Click any row to expand</span>
      </div>
      {/* Horizontal scroll fallback for tablet widths that show all columns
          but can't quite fit them. On `sm` the Published/Source/Body columns
          collapse via `hidden sm:table-cell`, so phone widths just stack. */}
      <div className="-mx-3 sm:mx-0 overflow-x-auto">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className="w-6" />
              <TableHead className="hidden sm:table-cell w-36">Published</TableHead>
              <TableHead className="hidden md:table-cell w-28">Source</TableHead>
              <TableHead>Title / snippet</TableHead>
              <TableHead className="hidden sm:table-cell w-24">Body</TableHead>
              <TableHead className="w-20 sm:w-28">Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {items.map((item) => (
              <NewsRow key={item.id} item={item} />
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}
