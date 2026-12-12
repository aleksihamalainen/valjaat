# Roadmap

Possible directions for Valjaat after the MVP. These are ideas, not commitments: no order, versions or dates. A direction becomes work only when it gets a spec under [specs/](specs/). Several would touch existing ADRs, which a spec may propose superseding.

## Installation and distribution

Today Valjaat runs from a clone with `uv run --project`. A first release would make it installable and runnable from anywhere, with versioning and a changelog. The distribution options are left to a release-engineering spec.

## Context management and compaction

Long sessions eventually fill the context window, and output caps are the only protection today. Compaction must add to the history, not rewrite it ([ADR 003](adr/003-append-only-history.md)), so the open question is how to summarise without breaking thinking replay or the prompt cache.

## Session persistence and resumption

Every session ends with the process. The JSONL transcript already records every message in order, so it is a natural starting point for resuming. `OpaqueBlock` data would need to round-trip exactly.

## More model providers

OpenAI and local models such as Ollama. The `Provider` protocol and neutral message types ([ADR 002](adr/002-provider-neutral-messages.md)) are the seam for this. Open questions: how each provider handles thinking and streaming tool input, and what happens to `OpaqueBlock`s from another provider.

## Planning and task management

Helping the model keep a plan or task list across a long turn, such as a todo tool, and showing it to the developer.

## Sandboxed execution

Bash runs unsandboxed today, with approval as the only barrier ([ADR 006](adr/006-approval-and-safety-model.md)). Running commands in a container or similar isolation is the expected next safety step, and it could loosen the approval rules for commands.

## Terminal user experience

A richer interface, such as a full TUI, behind the existing `AgentUI` protocol, which already keeps `loop.py` free of I/O. Smaller items include better rendering of streamed Markdown and tool output.

## Skills, MCP and subagents

Extending what the agent can do: loadable instructions (skills), external tools over MCP, and delegating subtasks to subagents with their own context. Each touches the frozen tool list ([ADR 003](adr/003-append-only-history.md)) and approval policy.

## Evaluation and benchmarking

A repeatable way to measure whether a change makes the agent better: a set of small task repos like `examples/buggy_calc`, scored automatically, with cost and token tracking.

## Smaller gaps from the MVP

- Load `AGENTS.md` (or similar) from the target repo into the system prompt.
- A dedicated search tool, so `rg` doesn't need approval every time.
- Run read-only tool calls concurrently ([ADR 005](adr/005-sequential-synchronous-execution.md)).
- CI for `just check`.
