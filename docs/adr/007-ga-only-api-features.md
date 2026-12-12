# 007: Only generally available API features

**Status:** Accepted (2026-10-31)

## Context

The Anthropic API and SDK offer beta features alongside generally available ones, through beta endpoints, beta headers and `client.beta.*`. Several are relevant to an agent harness, including the SDK's Tool Runner and server-side fallbacks after a refusal.

## Decision

The project owner decided that Valjaat uses only generally available API features: no beta endpoints, no beta headers and no `client.beta.*`. Beta features can change or be withdrawn, and Valjaat should rest only on what is generally available. The rule is in `AGENTS.md`.

## Alternatives considered

None were recorded.

## Consequences

- The SDK's Tool Runner is ruled out, as well as by [ADR 001](001-own-the-agent-loop.md).
- A refusal just ends the turn. The server-side fallback to another model is beta, so it isn't used. Recovering needs no API feature: the refused reply is discarded, and the developer can rephrase.
- Before a new spec uses an API feature, check that it is generally available. A beta feature would need a new ADR that supersedes this one.
