from pathlib import Path

import pytest

from valjaat.approvals import Approvals, Decision
from valjaat.tools import Tool, make_tools


def tool(root: Path, name: str) -> Tool:
    return next(t for t in make_tools(root) if t.name == name)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "a.txt").write_text("hi")
    (root / ".env").write_text("SECRET=1")
    (root / "harmless.txt").symlink_to(root / ".env")
    return root


SECRET = "may contain secrets"


@pytest.mark.parametrize(
    ("name", "path", "expected"),
    [
        # Reads run without asking.
        ("read_file", "a.txt", Decision("allow")),
        ("list_dir", None, Decision("allow")),
        ("list_dir", "sub", Decision("allow")),
        # Writes ask, and offer "always".
        ("write_file", "a.txt", Decision("ask", "write_file changes files")),
        ("edit_file", "a.txt", Decision("ask", "edit_file changes files")),
        # Secret files ask even for reads, and never offer "always".
        ("read_file", ".env", Decision("ask", f".env {SECRET}", can_always=False)),
        ("read_file", ".env.local", Decision("ask", f".env.local {SECRET}", can_always=False)),
        ("read_file", "certs/server.pem", Decision("ask", f"certs/server.pem {SECRET}", False)),
        ("read_file", "id_ed25519", Decision("ask", f"id_ed25519 {SECRET}", can_always=False)),
        ("read_file", ".git/config", Decision("ask", f".git/config {SECRET}", can_always=False)),
        ("list_dir", ".git", Decision("ask", f".git {SECRET}", can_always=False)),
        ("write_file", ".env", Decision("ask", f".env {SECRET}", can_always=False)),
        # The check runs on the resolved path, so a symlink to a secret asks too.
        ("read_file", "harmless.txt", Decision("ask", f"harmless.txt {SECRET}", False)),
        # Anything outside the working directory is denied.
        ("read_file", "../x", Decision("deny", "../x is outside the working directory.")),
        ("write_file", "/etc/x", Decision("deny", "/etc/x is outside the working directory.")),
    ],
)
def test_decide(root: Path, name: str, path: str | None, expected: Decision) -> None:
    input = {} if path is None else {"path": path}

    assert Approvals(root).decide(tool(root, name), input) == expected


def test_always_allows_that_tool_for_the_session(root: Path) -> None:
    approvals = Approvals(root)
    write, edit = tool(root, "write_file"), tool(root, "edit_file")

    approvals.grant(write)

    assert approvals.decide(write, {"path": "b.txt"}) == Decision("allow")
    # The grant is per tool...
    assert approvals.decide(edit, {"path": "b.txt"}).verdict == "ask"
    # ...and never covers secret files or the outside.
    assert approvals.decide(write, {"path": ".env"}).verdict == "ask"
    assert approvals.decide(write, {"path": "../x"}).verdict == "deny"
