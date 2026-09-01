// [review:need-review] reports-copy-01
// summary: one report opened — the header with a copy-the-whole-thing button,
// the narrative, then one section per metric group, each of which knows how to
// say "collected before I existed".
import { useState } from "react";

import { useReportQuery } from "@/api/reports";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

import { CostTables } from "./CostTables";
import { DivergenceTable } from "./DivergenceTable";
import { DuplicatesTable } from "./DuplicatesTable";
import { formatMoment } from "./format";
import { FunnelTable } from "./FunnelTable";
import { NarrativeBlock } from "./NarrativeBlock";
import { NotCollected } from "./NotCollected";
import { RefusalsTable } from "./RefusalsTable";
import { ReliabilityTables } from "./ReliabilityTables";
import { SeatsTables } from "./SeatsTables";
import { SpeedTables } from "./SpeedTables";
import { reportToMarkdown } from "./toMarkdown";
import { TradingTables } from "./TradingTables";

/**
 * One report: the narrative, then the numbers it was written from.
 *
 * The narrative leads because it is what a reader starts with, and every
 * figure in it comes from the tables below — the model is given the metrics
 * and told to state no number that is not among them.
 *
 * Below it the order is the order the pipeline runs in — what came in, what was
 * decided, where the stages disagreed, what was duplicated, what it cost and
 * how long it took — and then the three groups that judge the result rather
 * than describe the work: what broke, what the trades were worth, and how the
 * consilium's seats behaved. Each group added after the first slice may be
 * absent from an older report, and absent is rendered as "not collected",
 * never as zero.
 */
/** How long the button says "Copied" before going back to its own label. */
const COPIED_FEEDBACK_MS = 2000;

export function ReportDetail({ reportId }: { reportId: number }) {
  const { data, isLoading, isError, error } = useReportQuery(reportId);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">(
    "idle",
  );

  if (isLoading || !data) {
    return (
      <Card>
        <CardContent className="pt-6">
          <p className="text-sm text-muted-foreground">
            {isError
              ? `Failed to load: ${error instanceof Error ? error.message : "unknown error"}`
              : "Loading…"}
          </p>
        </CardContent>
      </Card>
    );
  }

  const metrics = data.metrics;

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">Report #{data.id}</CardTitle>
          <div className="flex items-center gap-2">
            <Badge variant={metrics.has_data ? "success" : "secondary"}>
              {metrics.has_data ? data.report_type : "no data"}
            </Badge>
            <Button
              type="button"
              variant="ghost"
              className="h-7 px-2 text-xs"
              onClick={() => {
                // Every section, as Markdown — the tables survive a paste into
                // an issue, which plain selected text does not.
                navigator.clipboard
                  .writeText(reportToMarkdown(data))
                  .then(() => setCopyState("copied"))
                  // The clipboard needs a secure origin; over plain http on a
                  // LAN address it rejects, and silence would read as success.
                  .catch(() => setCopyState("failed"))
                  .finally(() => {
                    setTimeout(() => setCopyState("idle"), COPIED_FEEDBACK_MS);
                  });
              }}
            >
              {copyState === "copied"
                ? "Copied"
                : copyState === "failed"
                  ? "Copy failed"
                  : "Copy report"}
            </Button>
          </div>
        </div>
        <CardDescription className="text-xs">
          {formatMoment(data.period_start)} → {formatMoment(data.period_end)} ·
          collected {formatMoment(data.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        {metrics.has_data ? null : (
          <p className="text-sm text-muted-foreground">
            Nothing ran in this window — every counter below is zero. That is an
            answer, not a failure.
          </p>
        )}
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Narrative</h3>
          <NarrativeBlock narrative={data.narrative} />
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Loss funnel</h3>
          <FunnelTable funnel={metrics.funnel} />
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Decision reasons</h3>
          <RefusalsTable byReason={metrics.refusals.by_reason} />
          <p className="text-xs text-muted-foreground">
            Seats that raised a veto: {metrics.refusals.veto_verdicts}
          </p>
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Stage divergence</h3>
          {metrics.divergence === undefined ? (
            <NotCollected />
          ) : (
            <DivergenceTable divergence={metrics.divergence} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Duplicate stories</h3>
          {metrics.duplicates === undefined ? (
            <NotCollected />
          ) : (
            <DuplicatesTable duplicates={metrics.duplicates} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Money</h3>
          {metrics.cost === undefined ? (
            <NotCollected />
          ) : (
            <CostTables cost={metrics.cost} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Speed</h3>
          {metrics.speed === undefined ? (
            <NotCollected />
          ) : (
            <SpeedTables speed={metrics.speed} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Reliability</h3>
          {metrics.reliability === undefined ? (
            <NotCollected />
          ) : (
            <ReliabilityTables reliability={metrics.reliability} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Trading result</h3>
          {metrics.trading === undefined ? (
            <NotCollected />
          ) : (
            <TradingTables trading={metrics.trading} />
          )}
        </section>
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Consilium seats</h3>
          {metrics.seats === undefined ? (
            <NotCollected />
          ) : (
            <SeatsTables seats={metrics.seats} />
          )}
        </section>
      </CardContent>
    </Card>
  );
}
