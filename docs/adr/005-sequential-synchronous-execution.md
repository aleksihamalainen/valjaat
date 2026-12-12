# 005: Sequential, synchronous execution

**Status:** Accepted (2026-10-31)

## Context

The model can ask for several tools in one reply. Valjaat has one user, one conversation and a blocking approval prompt.

## Decision

- Tool calls from one reply run one at a time, in the order the model gave them.
- The code is synchronous throughout, with no `async` and no threads.

## Alternatives considered

- **Running tool calls in parallel.** Faster for several reads, but approval prompts would compete, and edits could race each other.
- **`async` code.** It adds complexity with no benefit for a single user waiting at a single prompt.

## Consequences

- Approval prompts appear one at a time, in the order the model asked.
- Ctrl-C works naturally: `KeyboardInterrupt` arrives in the one place that is running.
- Several reads in one reply are slower than they could be. Running read-only tools concurrently could be added later without changing anything else.
- A denied call doesn't cancel the calls after it in the same reply. They still run, and the model sees every result together.
