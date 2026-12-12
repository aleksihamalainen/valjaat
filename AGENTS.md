# Agent rules for Valjaat

Valjaat is a minimal coding agent harness, built to learn how agents work inside.

## Docs

| Path | What it is |
|---|---|
| `docs/architecture.md` | The current design: modules, dependencies, invariants, safety boundaries. Living. |
| `docs/how-it-works.md` | A walk through one request, for learning. Living. |
| `docs/adr/` | Significant decisions and their reasoning. Historical. |
| `docs/specs/` | One spec per substantial feature. Historical once completed. |
| `docs/roadmap.md` | Possible future directions. Not commitments. |

Keep the living docs true to the code: when a change affects them, update them in the same change. Don't rewrite historical specs or ADRs for later changes; fixing typos and broken links is fine.

## Feature workflow

Substantial features need a spec: a new capability, a change across modules, or anything that touches an invariant or an ADR. Small fixes and straightforward changes don't.

1. Discuss the feature's motivation, requirements and constraints with the user.
2. Explore the existing implementation and the relevant docs.
3. Propose a technical design, with the important alternatives and trade-offs.
4. Once agreed, save the spec as `docs/specs/NNN-name.md` with status `planned`. The user's instruction to implement it is the approval to start.
5. Implement incrementally, following the spec's steps.
6. Verify each step with appropriate tests and validation.
7. Explain significant implementation decisions and how the code works.
8. Update the spec's step table and status (`in progress`), and any living docs affected.
9. Record new significant architectural decisions as ADRs.
10. Mark the spec `completed` once its acceptance criteria are met.

Don't silently deviate from an agreed spec or an ADR. Raise it with the user, then update the spec or propose a new ADR that supersedes the old one.

**Spec format:** a status line (`planned`, `in progress` or `completed`, with the date), then Motivation, Requirements, Non-goals, Design, Steps (a table with a state column), and Acceptance criteria. Keep the step table current, so a fresh session can continue from the spec alone. See `docs/specs/001-mvp.md` for an example.

**ADR format:** `docs/adr/NNN-name.md` with a status line (`Accepted`, or `Superseded by NNN`, with the date if known), then Context, Decision, Alternatives considered (only ones actually considered), and Consequences. Each ADR is self-contained. To change a decision, write a new ADR and update only the old one's status line.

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
