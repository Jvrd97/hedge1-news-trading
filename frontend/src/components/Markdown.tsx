import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

/**
 * Compact Markdown renderer for LLM output (consilium turns, verdict bodies).
 *
 * The models answer in Markdown — headings, bold, bullet lists, tables — and a
 * raw <pre> dump makes those turns hard to read. Element classes are spelled
 * out here because the project does not pull in @tailwindcss/typography.
 */
export function Markdown({ children }: { children: string }) {
  return (
    <div className="space-y-2 leading-relaxed break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h1 className="mt-3 text-sm font-semibold text-foreground first:mt-0">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="mt-3 text-sm font-semibold text-foreground first:mt-0">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="mt-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground first:mt-0">
              {children}
            </h3>
          ),
          h4: ({ children }) => (
            <h4 className="mt-2 text-xs font-semibold text-foreground first:mt-0">
              {children}
            </h4>
          ),
          p: ({ children }) => <p className="text-foreground/80">{children}</p>,
          strong: ({ children }) => (
            <strong className="font-semibold text-foreground">{children}</strong>
          ),
          em: ({ children }) => <em className="italic">{children}</em>,
          ul: ({ children }) => (
            <ul className="list-disc space-y-1 pl-5 text-foreground/80">
              {children}
            </ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal space-y-1 pl-5 text-foreground/80">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="pl-0.5">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-muted pl-3 text-muted-foreground">
              {children}
            </blockquote>
          ),
          a: ({ children, href }) => (
            <a
              href={href}
              target="_blank"
              rel="noreferrer"
              className="text-primary underline underline-offset-2"
            >
              {children}
            </a>
          ),
          code: ({ className, children }) => {
            // react-markdown marks fenced blocks with a language-* class; bare
            // inline code has none.
            const fenced = Boolean(className);
            return fenced ? (
              <code className="font-mono text-[11px]">{children}</code>
            ) : (
              <code className="rounded bg-muted/50 px-1 py-0.5 font-mono text-[11px] text-foreground">
                {children}
              </code>
            );
          },
          pre: ({ children }) => (
            <pre className="overflow-x-auto rounded bg-muted/40 p-2 text-foreground/80">
              {children}
            </pre>
          ),
          hr: () => <hr className="border-border" />,
          table: ({ children }) => (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                {children}
              </table>
            </div>
          ),
          th: ({ children }) => (
            <th className="border-b px-2 py-1 font-medium text-muted-foreground">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-border/50 px-2 py-1 align-top text-foreground/80">
              {children}
            </td>
          ),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
