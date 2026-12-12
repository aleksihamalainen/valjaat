# 006: Approval and safety model

**Status:** Accepted (2026-10-31)

## Context

Valjaat reads and writes files and runs shell commands on the developer's machine. The MVP has no isolation, and files the agent reads can contain prompt injection. Some protection can be enforced in code, and some only by the developer reading what they approve.

## Decision

- **Policy.** Reads run without asking. Writes and bash commands ask. Files that commonly hold secrets (`.env*`, key files, `.git/`) always ask, even for reads, and never offer "always".
- **Confinement.** File tools can't touch anything outside the working directory: the path is resolved, then checked with `is_relative_to(root)`. Bash can't be confined this way.
- **Grants.** At a prompt, `y` allows once, `n` denies, and `a` allows for the rest of the session: per tool for file edits, per exact command for bash.
- **Non-interactive runs.** With `-p` and no terminal, anything that would ask is denied.
- **Bash is not sandboxed.** An approved command runs as the current user with full access. The approval prompt is the only barrier, and the README says so prominently.
- `Approvals` is a concrete class, because a protocol with one implementation would be speculative.

## Alternatives considered

- **Granting a command prefix or program name for bash.** Easy to get around: `pytest; rm -rf ~` starts with `pytest`. Hence exact-command grants.

## Consequences

- Approval policy is pure and testable as a table, with no input or output.
- Denials reach the model as error results, so it adapts and doesn't crash.
- Secret-file checks are best effort, and they don't apply to bash: `cat .env` is caught only by the developer reading the prompt.
- Approving a command means trusting it. Real isolation, such as a container, is the expected next safety step. A spec for it would likely supersede the bash part of this decision.
