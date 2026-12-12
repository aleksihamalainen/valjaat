# How Valjaat works

A walk through one request, from prompt to tool result. For the module structure and invariants, see [architecture.md](architecture.md).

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
- **Denied:** `Approvals` said no, or the developer did. See below.
- **`ToolError`:** an expected failure, such as a missing file, written for the model to read.
- **Any other exception:** a bug in the tool. It is reported, not raised.

Input the SDK cannot parse at all fails while streaming, before there is a call to answer. The provider turns that into a `ProviderError`.

## How the file tools stay in the project

`tools.resolve_inside()` joins the path to the working directory, calls `resolve()`, and checks the result with `is_relative_to()`. `resolve()` follows symlinks and collapses `..`, and an absolute path replaces the root when joined, so one check covers all three ways out.

Files that often hold secrets (`.env*`, key files, anything under `.git/`) always need approval, even to read. The check runs on the resolved path, so a symlink to `.env` asks too.

Output is capped. `read_file` shows up to 2000 lines, 2000 characters per line and 50,000 characters in total. When it stops early, the result names the offset to continue from. `list_dir` shows up to 1000 entries. Truncation is always stated, so the model knows what it hasn't seen.

## How edits are approved

Between validation and running, `loop.execute()` asks `Approvals.decide()` about the call. It is pure policy, with no input or output, so it can be tested as a table:

| Call | Decision |
|---|---|
| Path outside the working directory | **deny**, and the model sees why |
| Secret file, any tool | **ask**, without offering "always" |
| `read_file`, `list_dir` | **allow** |
| `write_file`, `edit_file` already granted with `a` | **allow** |
| `write_file`, `edit_file` | **ask** |
| `bash`, exact command already granted with `a` | **allow** |
| `bash` | **ask**, showing the whole command |

On **ask**, the loop first calls the tool's `preview`, which works out the change and returns a unified diff without writing anything. Then it calls `AgentUI.approve()`, which shows the diff and returns `yes`, `no` or `always`:

- `yes` runs the call once.
- `no` returns an error result, *"The developer denied this edit_file call."*, and the loop moves on to the next call. The model reads the denial and adapts, and the system prompt tells it not to retry the same change unchanged.
- `always` runs the call and grants it for the session. The loop ignores it if the prompt didn't offer it. `Decision.always_for` says what the grant covers, and the prompt shows it: a whole file tool (except on secret files), or one exact bash command.

An edit that can't apply (no match, or several) fails in `preview`, so the developer is never asked to approve something that would fail anyway.

## How `edit_file` stays safe

`old_str` must occur exactly once. No match and many matches are both errors, and each message tells the model what to do next: re-read the file, or include more surrounding lines. Replacing the first of several matches would silently edit the wrong place.

Files are read and written with `newline=""`, so `\r\n` line endings survive an edit unchanged.

## How `bash` runs

`tools.bash()` runs `bash -c <command>` in the working directory with `subprocess.Popen`:

- **Its own process group** (`start_new_session=True`). On a timeout, `os.killpg` kills the shell and everything it started, so a `sleep 60 &` doesn't outlive the call. Ctrl-C goes only to Valjaat's process group, so the tool kills the command's group itself before passing the interrupt on.
- **No stdin.** A command that waits for input gets end-of-file and fails at once instead of hanging until the timeout.
- **Clean environment.** A copy of ours, minus `ANTHROPIC_API_KEY`.
- **Timeout.** 120 seconds by default, `timeout_s` up to 600. A timeout is an error result that still includes the output so far.
- **One output stream.** stdout and stderr are combined, so their lines stay in order, then `[exit code N]`. A failing exit code is a normal result, not an error: a failing `pytest` is information the model asked for.
- **Capped output.** Over 50,000 characters, the middle is cut and the result says how much is missing. The start and the end are kept, because that is where commands usually put what matters, such as pytest's summary.

Bytes that aren't UTF-8 are replaced, so binary output can't crash the tool.

### Why "always" matches the exact command

`a` for `bash` grants only the string that was approved. Matching a prefix or a program name would be easy to get around: `pytest; rm -rf ~` starts with `pytest`. So repeated runs of the same test command stop asking, and anything else asks again.

**Bash is not sandboxed.** An approved command runs as you, with your access to the whole machine. File confinement and the secret-file checks don't apply to it, so `cat .env` is only caught by you reading the prompt. The approval shows the whole command, even when the tool-call line above it is shortened.

## What happens on Ctrl-C

Ctrl-C raises `KeyboardInterrupt`, and `loop.run_turn()` catches it in the two places where it matters. In both cases the turn ends, the REPL goes back to the prompt, and the history is still valid to continue from. A Ctrl-C at the `>` prompt ends the session.

- **While a reply streams:** the reply is unfinished, so nothing from it was added to the history. The turn simply stops.
- **While tools run:** the reply with the tool calls is already in the history, and the API rejects a request where any call has no result. So every call still gets one: finished calls keep their real result, the call that was running is marked as interrupted and *may have partly taken effect*, and later calls are marked as not run. The model reads these on the next request.

A Ctrl-C while an approval prompt waits for an answer takes the same path as one during a tool run. `bash` also kills its command's process group before passing the interrupt on, because the command runs in its own group and never sees the Ctrl-C.

## Running one prompt with `-p`

`valjaat -p "..."` runs one turn and exits. The exit code says how the turn ended: 0 if the model finished, 130 after Ctrl-C, and 1 if it was refused, cut off, hit the step limit or the request failed.

If stdin is not a terminal, no one can answer an approval prompt. `Approvals(interactive=False)` then turns every "ask" into a "deny", with a reason the model reads: the call needed approval and this run can't ask anyone. Reads still run, and so do grants. Run `-p` in a terminal and it asks as usual.

## When the model refuses

A refusal is a normal reply with `stop_reason: "refusal"`. Like any incomplete reply, it is discarded and never runs a tool. When the API says why (`stop_details`, a category such as `cyber` and sometimes an explanation), the provider puts that on `Turn.stop_detail`, and the terminal shows it.

Recovery needs nothing special. The refused user message stays in the history, because history is append-only, and the next prompt follows it, so the developer can rephrase and carry on. The API's own fallback to another model is a beta feature, so Valjaat doesn't use it.

## Token counts

The loop passes the usage of every request to `AgentUI.on_usage`, including replies that were discarded, since those cost tokens too. The terminal adds them up over the turn and prints one line at its end:

```
[tokens: 3,582 in (1,668 read from cache, 1,908 written), 225 out]
```

The API reports cached input separately from `input_tokens`, so total input is the sum of all three. Cache reads cost about a tenth of fresh input, and writes a little more than fresh input.

## The transcript

Every session writes a JSONL file to `~/.local/state/valjaat/transcripts/` (or under `$XDG_STATE_HOME`), and the REPL prints its path at start. It can hold secrets the agent read, so only you can read it (mode `0600`).

`Transcript` wraps the provider, so it sees each request just as the model does. One JSON object per line:

| `type` | When |
|---|---|
| `session` | First line: model, effort, system prompt and tool definitions |
| `message` | Each history message, once, in order |
| `reply` | After each request: stop reason, token usage, and for a refused or cut-off reply the `discarded` blocks, which never reach the history |
| `error`, `interrupted` | A request that failed or was cancelled |

Writing messages is simple because history is append-only: `sync()` writes everything after the last message it wrote. It runs before each request and at the end of each turn.

## The whole thing, once

`examples/buggy_calc` holds the definition of done. `percent_change` divides by the new value instead of the old one, so two of its six tests fail. Here is a real run, with every approval answered `y`:

```
> The test suite fails. Find out why and fix it.
→ bash command=ls; python -m pytest -x -q 2>&1 | tail -30
  bash runs a command. Allow? [y]es, [n]o, [a]lways for this exact command: y
  ✓ 18 lines
→ read_file path=calc.py
  ✓ 22 lines
→ edit_file path=calc.py old_str=/ new * 100 new_str=/ old * 100
  -    return (new - old) / new * 100
  +    return (new - old) / old * 100
  edit_file changes files. Allow? [y]es, [n]o, [a]lways for edit_file: y
  ✓ 1 line
→ bash command=python -m pytest -q 2>&1 | tail -15
  bash runs a command. Allow? [y]es, [n]o, [a]lways for this exact command: y
  ✓ 3 lines
The suite now passes (6 tests). The bug was in `percent_change` in `calc.py`. ...
[tokens: 8,599 in (5,979 read from cache, 2,610 written), 372 out]
```

Four requests made up one turn, and the transcript shows how. The model put `edit_file` and the second pytest run in the **same** reply, so their two results went back in one user message. `read_file` ran without a prompt, while the edit and both commands asked. From the second request on, most input was read from the cache, because each request repeats the one before it and adds a little.

**When the edit is denied**, the same turn goes differently. The denial is only the result of that one call, so the pytest call in the same reply still runs and still fails. On the next request the model reads both results. It doesn't retry the edit: it explains the cause, gives the one-line fix, and asks what you want to do.

`tests/test_loop.py::test_live_agent_fixes_the_example` repeats the run on a copy of the example with every approval answered yes. It checks that pytest passes afterwards and that the tests themselves weren't changed. An early version of the test used a one-line system prompt, and the model then fixed the file with a bash command instead of `edit_file`. The real system prompt tells the model what each tool is for, and that changes which tool it picks.
