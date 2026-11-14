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
    # Whether "always" is offered. Secret files ask every time, so it never is for them.
    can_always: bool = True


@dataclass
class Approvals:
    """Decides whether a tool call may run. Holds the grants the developer made this session."""

    root: Path
    _granted: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.root = self.root.resolve()

    def decide(self, tool: Tool, input: dict[str, Any]) -> Decision:
        shown: str = input.get("path", ".")
        try:
            path = resolve_inside(self.root, shown)
        except ToolError as error:
            return Decision("deny", str(error))
        if is_sensitive(self.root, path):
            return Decision("ask", f"{shown} may contain secrets", can_always=False)
        if tool.kind == "read" or tool.name in self._granted:
            return Decision("allow")
        return Decision("ask", f"{tool.name} changes files")

    def grant(self, tool: Tool) -> None:
        """Allow this tool for the rest of the session, except on secret files."""
        self._granted.add(tool.name)
