import { useState } from "react";

import type { PromptMessage } from "@/api/llm";

interface PromptBlockProps {
  prompt: PromptMessage[] | null;
  /** Collapsed by default; the caller may force-open. */
  defaultOpen?: boolean;
}

/**
 * Collapsible "Prompt" viewer for a recorded LLM call.
 *
 * Renders the verbatim system + user messages. Legacy rows (prompt_text
 * null) show a clear "not recorded" message rather than crashing or
 * rendering an empty block.
 */
export function PromptBlock({ prompt, defaultOpen }: PromptBlockProps) {
  const [open, setOpen] = useState(defaultOpen ?? false);

  if (prompt === null) {
    return (
      <p className="text-xs text-muted-foreground">
        Prompt not recorded for legacy calls.
      </p>
    );
  }

  return (
    <section>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="w-full flex items-center justify-between text-xs uppercase tracking-wide text-muted-foreground mb-1 hover:text-foreground"
      >
        <span>Prompt ({prompt.length})</span>
        <span className="font-mono">{open ? "▾" : "▸"}</span>
      </button>
      {open ? (
        <div className="space-y-2">
          {prompt.map((message, idx) => (
            <div
              key={`${message.role}-${idx}`}
              className="text-xs border-l-2 border-border pl-2"
            >
              <div className="font-mono text-muted-foreground">
                {message.role}
              </div>
              <pre className="whitespace-pre-wrap break-words font-mono mt-0.5 text-foreground/80">
                {message.content}
              </pre>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}
