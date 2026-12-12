# 003: Append-only conversation history

**Status:** Accepted (2026-10-31)

## Context

The Messages API is stateless, so every request resends the whole conversation, including the model's earlier thinking blocks. Each thinking block carries a signature tied to everything before it: the system prompt, the tool list and all earlier messages. If any of that changes and the block is resent, the signature no longer matches and the API can reject the request.

The prompt cache also matches on an exact prefix of the request, so any change to an earlier part costs the cache.

## Decision

The history is append-only:

- `system` and `tools` are frozen at session start. The system prompt contains no timestamps or anything else that changes between requests.
- New messages are only ever added at the end. Earlier ones are never edited or removed.
- Future compaction must not rewrite part of the history.

## Alternatives considered

None were recorded. The signature check left no workable alternative while thinking blocks are replayed.

## Consequences

- Thinking replay and the prompt cache both keep working.
- A failed or refused request leaves its user message in place, and the next prompt simply follows it. The API treats consecutive user messages as one turn.
- A refused or cut-off reply is discarded before it reaches the history, rather than being added and then removed.
- The transcript can write only the messages added since its last write.
- Context management is constrained: compaction has to add to the history, not rewrite it.
