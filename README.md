# Valjaat

A minimal coding agent harness, built to learn how agents work inside. It runs in your terminal, reads and edits files in the current directory, and runs commands, asking you before each change.

It is small on purpose, so the whole agent can be read and understood. [How it works](docs/how-it-works.md) follows one request from prompt to tool result, [the architecture](docs/architecture.md) shows how the pieces fit together, and the rest of [`docs/`](docs/) explains the decisions behind the design.

> [!WARNING]
> **Commands are not sandboxed.** An approved `bash` command runs as you, with your access to the whole machine. The approval prompt is the only barrier. Files the agent reads can contain instructions written to mislead it (prompt injection), so read every command before you approve it. Only the file tools are kept inside the working directory.

## Install

Needs [uv](https://docs.astral.sh/uv/) and an Anthropic API key.

```
git clone https://github.com/aleksihamalainen/valjaat.git && cd valjaat
uv sync
export ANTHROPIC_API_KEY=...
```

## Use

Run it from the directory you want it to work in:

```
uv run --project /path/to/valjaat valjaat
```

Type a request at the `>` prompt. Ctrl-C stops the current turn, and Ctrl-C or Ctrl-D at the prompt ends the session.

| Option | Default | |
|---|---|---|
| `--model` | `claude-sonnet-5-5` | Use `claude-opus-5-5` for long, difficult work |
| `--effort` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `-p "..."` | | Run one prompt and exit. Without a terminal, anything that needs approval is denied. |

Reading files and listing directories runs without asking. Writing a file, editing one, running a command, and reading likely secrets (`.env*`, key files, `.git/`) all ask first:

- `y` allows once.
- `n` denies. The model is told, and adapts.
- `a` allows for the rest of the session: a whole file tool, or one exact command.

Each session writes a JSONL transcript of everything the model saw to `~/.local/state/valjaat/transcripts/`. Its path is printed at the start.

## Try it

`examples/buggy_calc` is a tiny project with a failing test:

```
cd examples/buggy_calc
uv run valjaat
> The test suite fails. Find out why and fix it.
```

The agent runs pytest, reads `calc.py`, shows the fix as a diff, runs pytest again and reports. Run `git checkout examples/buggy_calc` to put the bug back.

## Develop

```
uv run just check   # lint, format, types and offline tests
uv run just fix     # apply lint fixes and formatting
uv run just live    # tests against the real API; costs a little money
```
