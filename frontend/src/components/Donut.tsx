/**
 * Minimal CSS-only donut. Pass an ordered list of segments; the component
 * draws a conic-gradient ring with a hollow centre that shows the total label.
 * No external chart library — keeps the dashboard bundle tiny.
 */

import type { ReactNode } from "react";

export interface DonutSegment {
  label: string;
  value: number;
  color: string;
}

interface DonutProps {
  segments: DonutSegment[];
  size?: number;
  thickness?: number;
  centerLabel?: ReactNode;
  centerSub?: ReactNode;
}

export function Donut({
  segments,
  size = 140,
  thickness = 18,
  centerLabel,
  centerSub,
}: DonutProps) {
  const total = segments.reduce((sum, s) => sum + s.value, 0);
  // Empty / all-zero state: neutral grey ring so the layout doesn't collapse.
  const stops =
    total <= 0
      ? "var(--muted, #3f3f46) 0 100%"
      : (() => {
          let acc = 0;
          return segments
            .filter((s) => s.value > 0)
            .map((s) => {
              const start = (acc / total) * 100;
              acc += s.value;
              const end = (acc / total) * 100;
              return `${s.color} ${start}% ${end}%`;
            })
            .join(", ");
        })();
  return (
    <div className="flex flex-col items-center gap-2">
      <div
        className="relative rounded-full"
        style={{
          width: size,
          height: size,
          background: `conic-gradient(${stops})`,
        }}
      >
        <div
          className="absolute inset-0 m-auto rounded-full bg-card flex flex-col items-center justify-center"
          style={{
            width: size - thickness * 2,
            height: size - thickness * 2,
          }}
        >
          {centerLabel ? (
            <div className="text-xl font-semibold tabular-nums">
              {centerLabel}
            </div>
          ) : null}
          {centerSub ? (
            <div className="text-[10px] uppercase tracking-wide text-muted-foreground">
              {centerSub}
            </div>
          ) : null}
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1 text-xs">
        {segments.map((s) => (
          <div key={s.label} className="flex items-center gap-1.5">
            <span
              className="inline-block w-2.5 h-2.5 rounded-sm"
              style={{ background: s.color }}
            />
            <span className="text-muted-foreground">{s.label}</span>
            <span className="tabular-nums font-mono">{s.value}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
