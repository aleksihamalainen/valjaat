# 002: Provider-neutral message types

**Status:** Accepted (2026-10-31)

## Context

The loop, the transcript and the tests all handle the conversation history. Its shape could follow the Anthropic wire format, or Valjaat could define its own.

A purely neutral model isn't possible with this API. Thinking blocks are signed by the API and must be sent back exactly as they arrived.

## Decision

`messages.py` defines Valjaat's own types: `TextBlock`, `ToolCall`, `ToolResult`, `Message`, `Turn` and `Usage`. It has no SDK imports. Blocks that can't be represented portably, such as signed thinking, are stored verbatim in `OpaqueBlock(data: dict)` and never inspected. Only `providers/anthropic.py` converts between these types and the wire format.

## Alternatives considered

- **Store API-shaped dicts directly.** This is less code and shows the wire format plainly, but it spreads Anthropic's shapes through the loop and the tests.

## Consequences

- `loop.py` stays readable, and `FakeProvider` in the tests is trivial to write.
- `OpaqueBlock` marks exactly what isn't portable between providers. Another provider would have to drop or handle those blocks.
- The conversion functions are pure and tested on their own, including a byte-identical `OpaqueBlock` round trip.
- A new provider adds one module that implements the `Provider` protocol. The loop doesn't change.
