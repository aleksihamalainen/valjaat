from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from valjaat.tools import Tool, ToolError, resolve_inside

_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
_SSH_KEY_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}


def is_sensitive(root: Path, path: Path) -> bool:
    """Best effort: files that commonly hold secrets."""
    name = path.name
    return (
        ".git" in path.relative_to(root).parts
        or name == ".env"
        or name.startswith(".env.")
        or path.suffix in _SECRET_SUFFIXES
        or name in _SSH_KEY_NAMES
    )


@dataclass(frozen=True)
class Decision:
    verdict: Literal["allow", "ask", "deny"]
    # For "ask", why the developer is being asked. For "deny", the error the model sees.
    reason: str = ""
    # For "ask", what answering "always" would allow, or None if it isn't offered.
    # Secret files ask every time, so it never is for them.
    always_for: str | None = None


@dataclass
class Approvals:
    """Decides whether a tool call may run. Holds the grants the developer made this session."""

    root: Path
    # False when no one can answer a prompt, as with -p and no terminal. Then "ask" is "deny".
    interactive: bool = True
    _granted_tools: set[str] = field(default_factory=set)
    # Commands are granted one exact string at a time. "pytest" says nothing about "pytest; rm".
    _granted_commands: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.root = self.root.resolve()

    def decide(self, tool: Tool, input: dict[str, Any]) -> Decision:
        decision = self._decide(tool, input)
        if decision.verdict == "ask" and not self.interactive:
            reason = f"{decision.reason}, so it needs approval, but this run can't ask anyone"
            return Decision("deny", f"Denied: {reason}. Continue without it.")
        return decision

    def _decide(self, tool: Tool, input: dict[str, Any]) -> Decision:
        if tool.kind == "command":
            # Commands can't be confined or checked for secrets, so the developer judges each.
            if input["command"] in self._granted_commands:
                return Decision("allow")
            return Decision("ask", f"{tool.name} runs a command", "this exact command")
        shown: str = input.get("path", ".")
        try:
            path = resolve_inside(self.root, shown)
        except ToolError as error:
            return Decision("deny", str(error))
        if is_sensitive(self.root, path):
            return Decision("ask", f"{shown} may contain secrets")
        if tool.kind == "read" or tool.name in self._granted_tools:
            return Decision("allow")
        return Decision("ask", f"{tool.name} changes files", tool.name)

    def grant(self, tool: Tool, input: dict[str, Any]) -> None:
        """Allow this call for the rest of the session: the exact command, or the file tool
        everywhere except secret files."""
        if tool.kind == "command":
            self._granted_commands.add(input["command"])
        else:
            self._granted_tools.add(tool.name)
