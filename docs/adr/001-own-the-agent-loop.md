# 001: Own the agent loop

**Status:** Accepted (2026-10-31)

## Context

An agent is a loop: send the conversation to the model, run the tools it asks for, send the results back, and repeat until it stops asking. The Anthropic SDK offers a Tool Runner that does this. It is Anthropic's recommended default, and it handles approvals through hooks.

Valjaat exists to learn how agents work inside, and the loop is the core of that.

## Decision

Valjaat implements the loop itself, in `loop.run_turn()`, on top of the plain streaming Messages API. It doesn't use the SDK's Tool Runner.

## Alternatives considered

- **The SDK Tool Runner.** For shipping a product it would be the better choice. Here it would hide exactly the part the project is meant to teach, and it is a beta API, which [ADR 007](007-ga-only-api-features.md) rules out.

## Consequences

- Valjaat handles stop reasons, partial replies, tool errors and interrupts itself. Each of these is visible code, and each has offline tests.
- Valjaat decides what a tool failure means. It becomes an error result for the model and never an exception out of the loop.
- Approvals, Ctrl-C handling and the step limit sit directly in the loop, not behind SDK hooks.
- New API features that the runner would get for free must be added by hand.
