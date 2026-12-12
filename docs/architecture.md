# Architecture

How Valjaat is built today. This document is kept up to date with the code. For a narrative walk through one request, see [how-it-works.md](how-it-works.md). For why things are the way they are, see the [ADRs](adr/).

## Shape

Valjaat is a single-user, synchronous coding agent that runs in a terminal. It keeps one conversation per session, calls one model provider (Anthropic) and has five tools. The developer approves every risky step.

## Modules

| Module | Responsibility |
|---|---|
| `messages.py` | Provider-neutral data: `TextBlock`, `ToolCall`, `ToolResult`, `OpaqueBlock`, `Message`, `Turn`, `Usage`, `ProviderError` |
| `tools.py` | The `Tool` dataclass, input validation, path confinement, output caps, and the five tools: `read_file`, `list_dir`, `write_file`, `edit_file`, `bash` |
| `approvals.py` | `Approvals.decide()` (allow / ask / deny), session grants, sensitive-file detection |
| `loop.py` | `run_turn()` and `execute()`, plus the `Provider` and `AgentUI` protocols |
| `providers/anthropic.py` | `AnthropicProvider`: conversion to and from the wire format, streaming, error mapping |
| `transcript.py` | `Transcript`, a `Provider` wrapper that writes an append-only JSONL log |
| `cli.py` | Argument parsing, system prompt, REPL, `-p`, `TerminalUI`, and wiring everything together |

## Dependency direction

```
messages   tools                        (leaves: no internal imports)
              ↑
          approvals
              ↑
loop ──→ messages, tools, approvals
  ↑
providers/anthropic ──→ loop (TextCallback), messages, tools
transcript          ──→ loop (Provider, TextCallback), messages
cli                 ──→ everything
```

- `loop` depends on the concrete `Approvals` class, not on a protocol ([ADR 006](adr/006-approval-and-safety-model.md)).
- Providers import the callback type from `loop`, so `loop` never imports a provider.
- Only `providers/anthropic.py` imports `anthropic`. Only `cli.py` imports `rich`.

## Core abstractions

- **`Message` and blocks.** The history is a `list[Message]`, each holding blocks. `OpaqueBlock` carries provider data that must go back unchanged, such as signed thinking ([ADR 002](adr/002-provider-neutral-messages.md)).
- **`Turn`.** One model reply: its blocks, stop reason, usage and refusal detail. `Turn.incomplete` is true for any stop reason other than `end_turn`, `tool_use` or `stop_sequence`, including ones added to the API later.
- **`Provider` protocol.** `complete(history, on_text, on_thinking) -> Turn`. Implemented by `AnthropicProvider`, by `Transcript` (which wraps another provider) and by `FakeProvider` in `tests/conftest.py`.
- **`AgentUI` protocol.** Everything the loop shows or asks: streamed text, tool calls and results, approvals, stops, usage and interrupts. Implemented by `cli.TerminalUI` and by `ScriptedUI` in `tests/test_loop.py`.
- **`Tool`.** A name, description, JSON schema, `run`, an optional `preview` that returns a diff without side effects, and a `kind` (`read`, `write` or `command`) that approval policy uses.
- **`Approvals` and `Decision`.** Pure policy plus session grants. A `Decision` says what an "always" answer would cover, or that it isn't offered.

## Data flow

```
cli.repl ── user prompt ──→ history
   │
   └─→ loop.run_turn ──┬─→ provider.complete(history) ──→ Turn (streamed to AgentUI)
                       │      incomplete? discard, stop
                       │      append assistant message; no tool calls? done
                       ├─→ for each call: validate → Approvals.decide → (preview, AgentUI.approve) → Tool.run
                       └─→ append ONE user message with all results; repeat (≤ max_steps)
```

`cli` wraps the provider in `Transcript`, so the log records each request just as the model received it. [how-it-works.md](how-it-works.md) follows this flow step by step.

## Invariants

These are current constraints. Each rests on an ADR, and a future spec may propose superseding that ADR. Until then, code must keep to them.

1. **History is append-only.** `system` and `tools` are frozen at session start, and earlier messages are never edited or removed ([ADR 003](adr/003-append-only-history.md)).
2. **Every tool call gets exactly one result**, and all results from one reply go back in one user message. This holds even on Ctrl-C, where unrun calls are reported as interrupted.
3. **Tool failures never raise out of the loop.** Unknown tools, invalid input, denials, `ToolError` and unexpected exceptions all become `ToolResult(is_error=True)` ([ADR 001](adr/001-own-the-agent-loop.md)).
4. **Incomplete replies never run tools.** A refused or cut-off reply is discarded before it reaches the history.
5. **`loop.py` does no I/O.** It talks only to `AgentUI`.
6. **Execution is sequential and synchronous** ([ADR 005](adr/005-sequential-synchronous-execution.md)).
7. **Only `providers/anthropic.py` knows the wire format**, and only GA API features are used ([ADR 007](adr/007-ga-only-api-features.md)).

## Safety boundaries

See [ADR 006](adr/006-approval-and-safety-model.md) for the reasoning and [how-it-works.md](how-it-works.md#how-edits-are-approved) for the full decision table.

**Enforced in code:**
- File tools are confined to the working directory (`tools.resolve_inside`).
- Writes and commands ask. Sensitive files (`.env*`, key files, `.git/`) ask even for reads, and never offer "always".
- With `-p` and no terminal, "ask" becomes "deny".
- Tool input is validated against its schema before anything runs.
- Bash gets its own process group, a timeout that kills the whole group, no stdin, and an environment without `ANTHROPIC_API_KEY`.
- Output is capped and truncation is always stated. `max_steps` bounds each turn.
- The transcript is written with mode `0600`.

**Not enforced:** bash is not sandboxed. An approved command runs as the developer, outside the file confinement and the secret checks. The approval prompt is the only barrier (see the README warning).

## API facts the code relies on

**Documented API behaviour:**
- The API is stateless. Each request carries the full conversation.
- Thinking blocks must be sent back unmodified, and their signatures cover everything before them. This is why `OpaqueBlock` and append-only history exist.
- Top-level `cache_control` caches up to the last cacheable block, so the cached prefix moves forward as the conversation grows. Prefixes below the model's minimum size are silently not cached.
- With `eager_input_streaming`, the server streams tool input without validating it, so `tools.validate()` is the only check.
- A refusal is a normal reply with `stop_reason: "refusal"`, and it may carry `stop_details`.

**Observed experimentally** (SDK 2.3.0, `claude-sonnet-5-5`, during the MVP; recheck after upgrades):
- Top-level `cache_control` and `eager_input_streaming` work together on `client.messages.stream`.
- Thinking blocks survive `model_dump` and replay without signature errors across a multi-step tool run.
- The API accepts `maximum` in a tool schema alongside `eager_input_streaming`, but doesn't enforce it.
- A streamed refusal's `stop_details` arrives on `message_delta` and survives the SDK's final-message assembly.
- The SDK raises `ValueError` for tool input it can't parse when eager streaming is on, and `TypeError` when no credentials are found. `AnthropicProvider` maps both to `ProviderError`.
- With a minimal system prompt, the model sometimes edits files through `bash`, not `edit_file`. The real system prompt prevents this.

## Testing

Tests are offline by default: `FakeProvider` replays scripted turns, and tools run against real files in `tmp_path` and real subprocesses. Wire conversion is tested as pure functions. Tests marked `live` call the real API and run only with `just live`.
