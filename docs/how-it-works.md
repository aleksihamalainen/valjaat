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

## One agent turn

A user turn can take many requests. `loop.run_turn()` repeats one step until the model stops asking for tools:

1. Send the whole history to the provider and stream the reply to the `AgentUI`.
2. If the reply is incomplete (refused, or cut off at `max_tokens`), discard it and stop. A tool call cut off mid-input may still parse, as a truncated object, so nothing from that reply runs.
3. Append the reply to history. If it has no tool calls, the turn is over.
4. Run each tool call in order and append all the results in **one** user message. Every call must get a result, or the next request is rejected.

After `max_steps` steps the loop gives up and tells the UI. The history still ends with tool results, so the next prompt continues from a valid state.

`loop.py` never prints. It reports through the `AgentUI` protocol, which `cli.TerminalUI` implements for the terminal and `ScriptedUI` implements in the tests.

## How a tool call runs

`loop.execute()` turns every failure into a `ToolResult` with `is_error=True`, so the model reads what went wrong and adapts. Nothing a tool does can end the session:

- **Unknown tool name:** the result lists the tools that exist.
- **Invalid input:** `tools.validate()` checks it against the tool's schema first. Tools are sent with `eager_input_streaming`, so the API streams input as it is generated but no longer validates it. Our check is the only one.
- **`ToolError`:** an expected failure, such as a missing file, written for the model to read.
- **Any other exception:** a bug in the tool. It is reported, not raised.

Input the SDK cannot parse at all fails while streaming, before there is a call to answer. The provider turns that into a `ProviderError`.

## How the file tools stay in the project

`tools.resolve_inside()` joins the path to the working directory, calls `resolve()`, and checks the result with `is_relative_to()`. `resolve()` follows symlinks and collapses `..`, and an absolute path replaces the root when joined, so one check covers all three ways out.

Files that often hold secrets (`.env*`, key files, anything under `.git/`) are refused even inside the project. The check runs on the resolved path, so a symlink to `.env` is refused too. Step 3 turns this refusal into an approval prompt.

Output is capped. `read_file` shows up to 2000 lines, 2000 characters per line and 50,000 characters in total. When it stops early, the result names the offset to continue from. `list_dir` shows up to 1000 entries. Truncation is always stated, so the model knows what it hasn't seen.
