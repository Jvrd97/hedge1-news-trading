import type { NewsItem } from "@/api/news";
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

export function NewsTable({ items }: NewsTableProps) {
  if (items.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-8">
        No news ingested yet. Run <code className="font-mono">hedge1-cli hourly-chain</code>.
      </p>
    );
  }

  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead className="w-36">Published</TableHead>
          <TableHead className="w-28">Source</TableHead>
          <TableHead>Title</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {items.map((item) => (
          <TableRow key={item.id}>
            <TableCell className="font-mono text-xs text-muted-foreground whitespace-nowrap">
              {formatDate(item.published_at)}
            </TableCell>
            <TableCell className="text-xs text-muted-foreground truncate max-w-[112px]">
              {item.source}
            </TableCell>
            <TableCell>
              <a
                href={item.url}
                target="_blank"
                rel="noopener noreferrer"
                className="hover:underline text-foreground line-clamp-2"
              >
                {item.title || item.url}
              </a>
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
