# Agent rules for Valjaat

Valjaat is a minimal coding agent harness, built to learn how agents work inside. See `PLAN.md` for the design, the trade-offs and step status.

## Commands

- `uv run just check`: lint, format check, type check and offline tests. Must pass before every commit.
- `uv run just fix`: apply lint fixes and formatting.
- `uv run just live`: tests against the real API. These cost money, so run them only when asked.

## Code rules

- Keep it small. No agent frameworks, and no abstraction without two real uses.
- Add a dependency only when the standard library or an existing dependency can't reasonably do the job.
- Type-annotate everything.
- Only `src/valjaat/providers/anthropic.py` imports the `anthropic` SDK.
- Use only generally available API features. No beta endpoints, headers or `client.beta.*`.
- `loop.py` never prints or reads input. It talks to the `AgentUI` protocol.
- History is append-only. Never edit earlier messages, and freeze `system` and `tools` at session start.
- Tool failures and denials become error results for the model. They never raise out of the loop.
- Write a comment only when the reason isn't obvious from the code.

## Tests

- Offline by default. Use `FakeProvider` for the loop, and real files and subprocesses for tools.
- Mark anything that calls the API with `@pytest.mark.live`.

## Commits

Work directly on `main`. Commit only when the user asks, using Conventional Commits.
