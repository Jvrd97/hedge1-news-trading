# [review:need-review] chat-memory
# summary: chat package — the operator's single conversation with the model,
# plus the durable facts it remembers across conversations.
"""Operator chat with memory.

One thread, one operator. Short-term memory is the last `HISTORY_MESSAGES`
messages; long-term memory is `chat_memory`, injected into every system prompt
and grown by a cheap extraction call after each reply. The model is reached
only through `analysis.api.complete_text` (ADR-0003/0013).
"""
