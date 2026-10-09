// [review:need-review] chat-memory
// summary: typed client for /api/chat — the thread (read, send, clear) and the
// assistant's long-term memory facts (list, add, delete).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "./client";

export type ChatRole = "user" | "assistant";

export interface ChatMessage {
  id: number;
  role: ChatRole;
  content: string;
  created_at: string;
}

export interface MemoryFact {
  id: number;
  content: string;
  /** The assistant message the fact was extracted from; null when typed by hand. */
  source_message_id: number | null;
  created_at: string;
}

interface Deleted {
  deleted: number;
}

const MESSAGES_KEY = ["chat", "messages"] as const;
const MEMORY_KEY = ["chat", "memory"] as const;

const JSON_HEADERS = { "Content-Type": "application/json" };

export function useChatMessagesQuery() {
  return useQuery<ChatMessage[]>({
    queryKey: MESSAGES_KEY,
    queryFn: () => apiFetch<ChatMessage[]>("/api/chat/messages"),
  });
}

export function useSendChatMessage() {
  const queryClient = useQueryClient();
  return useMutation<ChatMessage, Error, string>({
    mutationFn: content =>
      apiFetch<ChatMessage>("/api/chat/messages", {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ content }),
      }),
    // Refetch on failure too: a 503 still stored the operator's message.
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: MESSAGES_KEY });
      void queryClient.invalidateQueries({ queryKey: MEMORY_KEY });
    },
  });
}

export function useClearChat() {
  const queryClient = useQueryClient();
  return useMutation<Deleted, Error, void>({
    mutationFn: () => apiFetch<Deleted>("/api/chat/messages", { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: MESSAGES_KEY });
    },
  });
}

export function useMemoryQuery() {
  return useQuery<MemoryFact[]>({
    queryKey: MEMORY_KEY,
    queryFn: () => apiFetch<MemoryFact[]>("/api/chat/memory"),
  });
}

export function useAddMemoryFact() {
  const queryClient = useQueryClient();
  return useMutation<MemoryFact, Error, string>({
    mutationFn: content =>
      apiFetch<MemoryFact>("/api/chat/memory", {
        method: "POST",
        headers: JSON_HEADERS,
        body: JSON.stringify({ content }),
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: MEMORY_KEY });
    },
  });
}

export function useDeleteMemoryFact() {
  const queryClient = useQueryClient();
  return useMutation<Deleted, Error, number>({
    mutationFn: factId => apiFetch<Deleted>(`/api/chat/memory/${factId}`, { method: "DELETE" }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: MEMORY_KEY });
    },
  });
}
