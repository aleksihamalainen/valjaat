# 004: Custom tool implementations

**Status:** Accepted (2026-10-31)

## Context

Anthropic offers built-in `bash` and text-editor tools that are tuned for the model. The text editor packs view, create and replace into one tool.

Valjaat approves calls per tool: reads run freely, while writes and commands ask. A tool that both reads and writes can't be approved that way.

## Decision

Valjaat defines its own tools with its own schemas: `read_file`, `list_dir`, `write_file`, `edit_file` and `bash`. `list_dir` exists so that listing a directory needs no approval. Without it, every `ls` would be a bash command and need a prompt, and "always allow" wouldn't help, because bash grants match exact commands.

## Alternatives considered

- **Anthropic's built-in `bash` and text-editor tools.** They are tuned for the model, but the combined editor rules out per-tool approval.

## Consequences

- Each tool has exactly one kind (`read`, `write` or `command`), so approval policy can depend on it.
- The schemas are portable to other providers and show how tool design works.
- Valjaat writes its own tool descriptions, and they must say when to use each tool, not just what it does. The system prompt also matters: with a minimal one, the model sometimes edits files through `bash`.
- Valjaat validates tool input itself (see [architecture](../architecture.md#api-facts-the-code-relies-on)).
- Search (`rg`) stays in bash for now, so it asks every time.
