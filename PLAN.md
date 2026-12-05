# Valjaat plan

## Status

| Step | State |
|---|---|
| 0. Scaffold | done |
| 1. Chat | done |
| 2. Agent loop, read-only | done |
| 3. Editing and approvals | done |
| 4. Bash | done |
| 5. Robustness | done |
| 6. Definition of done | done |

## Context

Valjaat is a small Python coding agent, built to learn how agents work inside.

**Definition of done:** pointed at a small repo with a failing test, Valjaat reads the code, edits it, runs pytest, confirms the pass and reports back, with user approval at each risky step.

The agent writes all the code. Each step ends with a walkthrough of what was built and why it works.

## 1. MVP scope

The MVP covers an interactive conversation, an agent loop with tool calling, reading and editing files, shell commands, context across turns, and basic safeguards. It also includes:

| Feature | Why |
|---|---|
| **`list_dir`** | Only dedicated tools can skip approval. Without it, every `ls` needs a prompt, and "always allow" doesn't help because it matches exact commands. Search (`rg`) stays in bash for now. |
| **Prompt caching** | One argument. Each loop step resends the whole history, and cached input costs far less than fresh input. |
| **Output caps** | Compaction is out of scope, so capping tool output is the only protection against one huge log filling the context. Truncation is always stated in the result. |
| **`-p`, JSONL transcript, token counts** | Each is about 20 lines. The transcript shows exactly what the model saw, which is the best learning tool here. |

**Out of scope:** compaction, subagents, MCP, plugins, TUI, session resume, extra providers, `AGENTS.md` loading from target repos, CI.

## 2. Architecture

```
pyproject.toml, uv.lock, .python-version
README.md, AGENTS.md, CLAUDE.md, PLAN.md
docs/how-it-works.md
justfile
examples/buggy_calc/          # definition-of-done target
src/valjaat/
  messages.py    # provider-neutral blocks and messages; no imports from the SDK
  providers/
    anthropic.py # AnthropicProvider; the only SDK import
  loop.py        # run_turn() and the AgentUI and Provider protocols; no print or input
  tools.py       # Tool dataclass, input validation, path confinement, the 5 tools
  approvals.py   # allow / ask / deny decisions and session grants
  transcript.py  # append-only JSONL log
  cli.py         # argparse, REPL, terminal AgentUI, system prompt
tests/           # one test file per module, FakeProvider in conftest.py
```

Dependencies point one way: `cli` wires everything together, `loop` knows only `messages`, `tools` and the protocols it defines, and only `providers/anthropic.py` knows Anthropic. `AgentUI` is a protocol because it has two real implementations from day one: the terminal and a scripted test UI.

The heart of the project, in `loop.py`:

```python
def run_turn(history, provider, tools, approvals, ui, max_steps=50):
    for _ in range(max_steps):
        turn = provider.complete(history, on_text=ui.on_text)  # stream one reply
        if turn.incomplete:  # refusal, or cut off mid tool call
            ui.show_stop(turn)
            return  # never run a partial tool call
        history.append(assistant(turn.blocks))
        calls = turn.tool_calls
        if not calls:
            return  # the model is done
        results = [execute(c, tools, approvals, ui) for c in calls]
        history.append(user(results))  # all results in ONE message
    ui.show_limit_reached()
```

A tool failure or denial never raises out of the loop. It becomes a `tool_result` with `is_error`, so the model can read it and adapt. That one rule is most of what makes an agent resilient.

**Tools:** `read_file(path, offset?, limit?)`, `list_dir(path)`, `write_file(path, content)`, `edit_file(path, old_str, new_str)` and `bash(command, timeout_s?)`.

## 3. Dependencies and tooling

| Tool | Reason |
|---|---|
| `anthropic>=2.3,<3` | The official SDK. It brings its own dependencies (`pydantic`, `httpx2`), which is acceptable for official retries and stream handling. |
| `rich` | Coloured diffs in approval prompts, Markdown rendering of final answers, and correct colour handling when output isn't a terminal. Hand-written ANSI would need all of this redone. Used only in `cli.py`, so the rest of the code stays free of UI concerns. |
| Python 3.14, uv | The newest stable Python; uv handles the lockfile and running. |
| Ruff (lint and format), pyright basic, pytest | Fast and standard. |
| `just` (via `rust-just`) | One short name per task: `just check`, `just fix`, `just live`. A dev dependency, so `uv run just check` works after `uv sync` with no global install. |

The standard library covers the rest: `argparse`, `subprocess`, `difflib`, `pathlib`, `json`, `readline`.

## 4. Key decisions and trade-offs

**Own the loop instead of using the SDK Tool Runner.** The runner is Anthropic's recommended default and handles approvals through hooks, so for shipping a product it would be the better choice. But learning the loop is the point of this project, and the runner would hide it. It is also still a beta API. Cost: we own the stop-reason and error handling ourselves.

**Own message types, with a provider-specific escape hatch.** Neutral types keep `loop.py` readable and make `FakeProvider` trivial. The alternative, storing API-shaped dicts, is less code and shows the wire format directly, but it spreads Anthropic's shapes through the loop. The API makes a purely neutral model impossible, because thinking blocks are signed and must be returned unchanged. So `messages.py` has `TextBlock`, `ToolCall`, `ToolResult` and an `OpaqueBlock(data: dict)` that stores them verbatim. That is about 40 lines, and it shows exactly what isn't portable between providers.

**Append-only history is a hard rule.** The API is stateless, so we resend the whole conversation on every request, including the model's earlier thinking blocks. Each thinking block carries a signature tied to everything that came before it: the system prompt, the tool list and all earlier messages. If we change any of that and resend the block, the signature no longer matches and the API can reject the request. Keeping the history unchanged avoids this, and it also keeps the prompt cache working. So:
- `system` and `tools` are frozen at session start, with no timestamps.
- New messages are only ever added to the end. Earlier ones are never edited or removed.
- Future compaction must not rewrite part of the history.

**Custom tools instead of Anthropic's `bash` and text-editor tools.** The built-in tools are tuned for the model, but the text editor packs view, create and replace into one tool, which rules out per-tool approval. Custom schemas are portable and teach tool design. Cost: we write our own descriptions, and they need to say when to use each tool, not just what it does.

**Sequential tool execution.** The model can request several tools in one reply. Running them in order keeps approval prompts sane and avoids races between edits. Cost: slower parallel reads. We can add concurrency later for read-only tools.

**Synchronous code.** One user, one conversation, one blocking approval prompt, so `async` would add complexity without benefit. Ctrl-C works naturally.

### Model settings

| Setting | Value | Why |
|---|---|---|
| Model | `claude-sonnet-5-5`, `--model` to override | Fast and capable enough for small, well-defined coding tasks. Use `--model claude-opus-5-5` for long, difficult work. |
| Effort | `medium`, set explicitly, `--effort` to override | Good balance for coding; lower it to reduce cost |
| `max_tokens` | 64000 | Thinking counts against it, and truncated tool calls are costly |
| Thinking | `adaptive`, `display: "summarized"` | Thinking stays on, because it helps with coding. Without a display setting, the terminal goes silent between tool calls, because progress notes arrive inside thinking blocks. It also shows the reasoning, which suits a learning project. |
| Streaming | `eager_input_streaming: true` on each tool | Otherwise a large `write_file` is a long silent gap. The server stops validating inputs, so `tools.py` must validate them, which we want anyway. |

### Approval rules

`Approvals` is a concrete class, because a protocol with one implementation would be speculative.

- Reads run without asking, except sensitive files (see the safety table). Writes and bash ask.
- File tools can't touch anything outside the working directory. Bash can't be confined this way.
- At a prompt, `y` allows once, `n` denies, and `a` allows for the rest of the session: per tool for file edits, per exact command for bash.

### Safety: what the safeguards do and don't do

| Risk | Safeguard |
|---|---|
| Runaway loop | `max_steps` per user turn; the SDK's retries for transient API errors |
| Malformed tool input | Validated against the tool's schema before running; failures go back to the model as errors |
| Truncated or refused replies | Checked before any tool runs; the partial reply is discarded and the turn ends with a message saying why |
| File tools escaping the project | `resolve()` then `is_relative_to(root)`, which covers `..`, absolute paths and symlinks |
| Secrets reaching the API | `.env*`, key files and `.git/` always ask, even for reads and after `a`. Best effort only. |
| API key leaking to commands | `ANTHROPIC_API_KEY` removed from the bash environment |
| Hung or noisy commands | Timeout, process-group kill, closed stdin, capped output |
| Non-interactive runs | With `-p` and no TTY, anything that would ask is denied |
| Ctrl-C mid-turn | While streaming: drop the partial reply. During tools: report the unrun calls as interrupted, because every tool call needs a result or the next request fails. |

**Bash is not sandboxed.** An approved command runs as the current user, with that user's full access to the machine. The approval prompt is the only barrier, and file contents the agent reads can contain prompt injection. Approving a command means trusting it. That is also why `a` for bash matches only the exact command. The README will say all this prominently. Real isolation (a container) is the next safety step after the MVP.

## 5. Implementation steps

Vertical slices, so the riskiest part, real API behaviour, is tested first. `just check` must pass at the end of each step.

| # | Step | Tested by |
|---|---|---|
| 0 | **Scaffold:** `uv init --package`, tooling config, `justfile`, `AGENTS.md`, `CLAUDE.md` importing it, `PLAN.md`, `valjaat --version`. | `just check` passes |
| 1 | **Chat:** `messages.py`, `providers/anthropic.py` (streaming, caching, thinking settings, typed error handling), minimal REPL. | Unit: block conversion, including verbatim `OpaqueBlock` round trip. Live: a two-turn chat remembers context; with a prompt long enough to cache, the second request shows `cache_*` token usage. |
| 2 | **Agent loop, read-only:** `loop.py`, `AgentUI`, `tools.py` with validation, confinement, `read_file`, `list_dir`. | `FakeProvider` + scripted UI: tool round trip, several calls in one reply, unknown tool, bad input, `max_steps`, each stop reason. Live: "summarise this repo" takes several tool steps, proving thinking replay works. |
| 3 | **Editing and approvals:** `write_file`, `edit_file` (exact, unique match), `approvals.py`, diff preview, `y/n/a`. | Table test of every allow/ask/deny case; edit with 0, 1 and many matches; denied call reaches the model as an error. |
| 4 | **Bash:** timeout, process-group kill, capped output, cleaned environment, per-command `a`. | Real subprocess tests: exit codes, timeout kills children, truncation note, API key absent from env. |
| 5 | **Robustness:** Ctrl-C handling, `-p`, transcript, token counts, recovery after a refusal. | Fake tests of interrupt paths, plus a no-TTY deny test. |
| 6 | **Definition of done:** `examples/buggy_calc`, full live run, README, `docs/how-it-works.md`. | The verification below. |

## 6. Documentation and testing

**Docs:** kept deliberately small.
- `README.md`: install, usage, safety warning.
- `docs/how-it-works.md`: a walk through one request from prompt to tool result. Grown with each step, it doubles as a learning record.
- `AGENTS.md`: rules for agents working on this repo. `PLAN.md`: step status.
- Docstrings only where the reason isn't obvious.

**Tests:**
- **Most tests are offline.** `FakeProvider` replays scripted turns, so the loop is tested with no network, cost or flakiness.
- **Real effects stay real.** Tools run against `tmp_path` and real subprocesses. Mocks would hide exactly the bugs that matter here.
- **Conversion is tested as pure functions**, including `OpaqueBlock` staying byte-identical.
- **Live tests are marked `live`** and skipped by default. They spend real money, so they run only through `just live`, never in `just check`.
- No evals or coverage targets for the MVP.

## Verified during implementation

Checked against SDK 2.3.0 and the live API in Step 2:
- Top-level `cache_control` and `eager_input_streaming` work together on `client.messages.stream`.
- Thinking blocks survive `model_dump` and replay without signature errors across a multi-step tool run.
- The model often skips thinking entirely on easy tasks, even at `high` effort. The live replay test therefore uses a chained arithmetic puzzle at `max` effort.

Checked in Step 4:
- The API accepts `maximum` in a tool's input schema alongside `eager_input_streaming`. Our own `validate()` enforces it, since the server doesn't.
- `subprocess` keeps partial output across repeated `communicate()` calls after a timeout, so output from before a kill is not lost.

Checked in Step 5:
- A streamed refusal's `stop_details` (category, explanation) arrives on `message_delta` and survives the SDK's final-message assembly.
- Recovering from a refusal needs no API feature: the reply is discarded, the user message stays, and the next prompt follows it. Server-side refusal fallbacks are beta, so they stay out.
- A real Ctrl-C mid-stream stops the request cleanly. The partial reply never enters the history.

Checked in Step 6:
- The end-to-end run below works in a real terminal, both with every approval given and with the edit denied.
- A model given several calls in one reply often puts the test run right after the edit. A denied edit doesn't cancel that run, so the model sees the tests still failing and explains instead of retrying.
- With only a minimal system prompt, the model sometimes edits files through `bash` instead of `edit_file`, so the live test uses the real system prompt.

## End-to-end verification

```
uv sync && uv run just check
uv run just live               # needs ANTHROPIC_API_KEY; small real cost
cd examples/buggy_calc && uv run valjaat
> The test suite fails. Find out why and fix it.
```

Expected: `list_dir` and `read_file` run with no prompt, the edit shows a diff and asks, pytest asks, the fix is applied, a second pytest run passes, and the agent reports what it changed. The transcript shows every message. Denying one approval mid-run must lead the agent to adapt, not crash.
