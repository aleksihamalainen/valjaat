# How Valjaat works

A walk through one request, grown with each step of the plan.

## One chat turn

1. `cli.repl()` reads a line and appends it to `history` as a `Message`.
2. `AnthropicProvider.complete()` converts the whole history to API dicts and streams a request. The API is stateless, so every request carries the full conversation.
3. Stream events arrive as they are generated. Text goes to `on_text` and thinking summaries go to `on_thinking`, which is how the terminal shows progress.
4. The SDK assembles the final message from those events. `block_from_api` converts it to our own blocks and returns a `Turn`.
5. If the turn is complete, the REPL appends it to `history`. If it was refused or cut off, the REPL discards it and says why.

## Why our own message types

`loop.py` and the tests only ever see `TextBlock`, `ToolCall`, `ToolResult` and `OpaqueBlock`, so only `providers/anthropic.py` knows the wire format.

`OpaqueBlock` is the exception that proves the point. A thinking block is signed by the API and must go back exactly as it arrived, so we store it as a dict and never look inside.

## Why history only grows

Each thinking signature covers everything before it, and the prompt cache matches on an exact prefix. Editing an earlier message could invalidate both. So a failed request leaves its user message in place, and the next prompt simply follows it. The API treats consecutive user messages as a single turn.

## How the cache is used

`cache_control={"type": "ephemeral"}` at the top level of the request marks the last cacheable block, so the cached prefix moves forward as the conversation grows. Prefixes below the model's minimum size are not cached, and no error is raised. `Turn.usage` reports what was read and written.
