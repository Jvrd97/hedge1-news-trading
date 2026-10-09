// [review:need-review] chat-memory
// summary: Chat tab — one conversation with the assistant (Enter sends,
// Shift+Enter newline) and a side panel with the facts it remembers.
import { Send, Trash2 } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import {
  useAddMemoryFact,
  useChatMessagesQuery,
  useClearChat,
  useDeleteMemoryFact,
  useMemoryQuery,
  useSendChatMessage,
  type ChatMessage,
} from "@/api/chat";
import { Markdown } from "@/components/Markdown";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

function MessageBubble({ message }: { message: Pick<ChatMessage, "role" | "content"> }) {
  const isUser = message.role === "user";
  return (
    <div className={isUser ? "flex justify-end" : "flex justify-start"}>
      <div
        className={[
          "max-w-[85%] rounded-lg px-3 py-2 text-sm",
          isUser ? "bg-primary/15 text-foreground whitespace-pre-wrap break-words" : "bg-muted",
        ].join(" ")}
      >
        {isUser ? message.content : <Markdown>{message.content}</Markdown>}
      </div>
    </div>
  );
}

function MessageList({ pending }: { pending: string | null }) {
  const { data, isLoading, isError, error } = useChatMessagesQuery();
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const count = data?.length ?? 0;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [count, pending]);

  if (isLoading) return <p className="text-sm text-muted-foreground">Loading…</p>;
  if (isError) return <p className="text-sm text-destructive">{error.message}</p>;

  return (
    <div className="flex flex-col gap-3">
      {count === 0 && pending === null && (
        <p className="text-sm text-muted-foreground">
          No messages yet. Ask about positions, markets, news or the latest report.
        </p>
      )}
      {data?.map(m => <MessageBubble key={m.id} message={m} />)}
      {pending !== null && (
        <>
          <MessageBubble message={{ role: "user", content: pending }} />
          <p className="text-xs text-muted-foreground animate-pulse">Assistant is thinking…</p>
        </>
      )}
      <div ref={bottomRef} />
    </div>
  );
}

function Composer() {
  const [draft, setDraft] = useState("");
  const send = useSendChatMessage();
  const clear = useClearChat();
  const pending = send.isPending ? (send.variables ?? null) : null;

  const submit = () => {
    const content = draft.trim();
    if (content === "" || send.isPending) return;
    setDraft("");
    send.mutate(content);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const onClear = () => {
    if (window.confirm("Clear the whole conversation? Memory facts are kept.")) clear.mutate();
  };

  return (
    <Card className="flex flex-col min-h-[60vh]">
      <CardHeader className="flex flex-row items-center justify-between gap-2">
        <div>
          <CardTitle>Chat</CardTitle>
          <CardDescription>Sees live positions, the latest report, signals and news.</CardDescription>
        </div>
        <Button variant="outline" size="sm" onClick={onClear} disabled={clear.isPending}>
          Clear history
        </Button>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-3">
        <div className="flex-1 overflow-y-auto max-h-[60vh] pr-1">
          <MessageList pending={pending} />
        </div>
        {send.isError && <p className="text-sm text-destructive">{send.error.message}</p>}
        {clear.isError && <p className="text-sm text-destructive">{clear.error.message}</p>}
        <div className="flex items-end gap-2">
          <Textarea
            value={draft}
            onChange={e => setDraft(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="Message… (Enter to send, Shift+Enter for a new line)"
            className="max-h-48"
            disabled={send.isPending}
          />
          <Button
            size="icon"
            onClick={submit}
            disabled={send.isPending || draft.trim() === ""}
            aria-label="Send"
          >
            <Send />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function MemoryPanel() {
  const { data, isLoading, isError, error } = useMemoryQuery();
  const add = useAddMemoryFact();
  const remove = useDeleteMemoryFact();
  const [draft, setDraft] = useState("");

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const content = draft.trim();
    if (content === "") return;
    add.mutate(content, { onSuccess: () => setDraft("") });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Memory</CardTitle>
        <CardDescription>Facts the assistant keeps across conversations.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form onSubmit={onSubmit} className="flex gap-2">
          <Input
            value={draft}
            onChange={e => setDraft(e.target.value)}
            placeholder="Add a fact…"
            disabled={add.isPending}
          />
          <Button type="submit" size="sm" disabled={add.isPending || draft.trim() === ""}>
            Add
          </Button>
        </form>
        {add.isError && <p className="text-sm text-destructive">{add.error.message}</p>}
        {remove.isError && <p className="text-sm text-destructive">{remove.error.message}</p>}
        {isLoading && <p className="text-sm text-muted-foreground">Loading…</p>}
        {isError && <p className="text-sm text-destructive">{error.message}</p>}
        {data?.length === 0 && <p className="text-sm text-muted-foreground">Nothing remembered yet.</p>}
        <ul className="flex flex-col gap-2">
          {data?.map(fact => (
            <li key={fact.id} className="flex items-start gap-2 text-sm">
              <span className="flex-1 break-words">{fact.content}</span>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Forget this fact"
                onClick={() => remove.mutate(fact.id)}
                disabled={remove.isPending}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export function ChatPage() {
  return (
    <div className="mx-auto max-w-7xl p-4 md:p-6 grid gap-4 lg:grid-cols-[1fr_340px]">
      <Composer />
      <MemoryPanel />
    </div>
  );
}
