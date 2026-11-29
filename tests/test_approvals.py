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
        ("write_file", "a.txt", Decision("ask", "write_file changes files", "write_file")),
        ("edit_file", "a.txt", Decision("ask", "edit_file changes files", "edit_file")),
        # Secret files ask even for reads, and never offer "always".
        ("read_file", ".env", Decision("ask", f".env {SECRET}")),
        ("read_file", ".env.local", Decision("ask", f".env.local {SECRET}")),
        ("read_file", "certs/server.pem", Decision("ask", f"certs/server.pem {SECRET}")),
        ("read_file", "id_ed25519", Decision("ask", f"id_ed25519 {SECRET}")),
        ("read_file", ".git/config", Decision("ask", f".git/config {SECRET}")),
        ("list_dir", ".git", Decision("ask", f".git {SECRET}")),
        ("write_file", ".env", Decision("ask", f".env {SECRET}")),
        # The check runs on the resolved path, so a symlink to a secret asks too.
        ("read_file", "harmless.txt", Decision("ask", f"harmless.txt {SECRET}")),
        # Commands always ask, and "always" covers only that exact command.
        ("bash", None, Decision("ask", "bash runs a command", "this exact command")),
        # Anything outside the working directory is denied.
        ("read_file", "../x", Decision("deny", "../x is outside the working directory.")),
        ("write_file", "/etc/x", Decision("deny", "/etc/x is outside the working directory.")),
    ],
)
def test_decide(root: Path, name: str, path: str | None, expected: Decision) -> None:
    input = {"command": "ls"} if name == "bash" else {} if path is None else {"path": path}

    assert Approvals(root).decide(tool(root, name), input) == expected


def test_always_allows_that_tool_for_the_session(root: Path) -> None:
    approvals = Approvals(root)
    write, edit = tool(root, "write_file"), tool(root, "edit_file")

    approvals.grant(write, {"path": "a.txt"})

    assert approvals.decide(write, {"path": "b.txt"}) == Decision("allow")
    # The grant is per tool...
    assert approvals.decide(edit, {"path": "b.txt"}).verdict == "ask"
    # ...and never covers secret files or the outside.
    assert approvals.decide(write, {"path": ".env"}).verdict == "ask"
    assert approvals.decide(write, {"path": "../x"}).verdict == "deny"


def test_always_allows_only_that_exact_command(root: Path) -> None:
    approvals = Approvals(root)
    bash = tool(root, "bash")

    approvals.grant(bash, {"command": "pytest"})

    assert approvals.decide(bash, {"command": "pytest"}) == Decision("allow")
    assert approvals.decide(bash, {"command": "pytest; rm -rf ."}).verdict == "ask"
    assert approvals.decide(tool(root, "write_file"), {"path": "a.txt"}).verdict == "ask"


@pytest.mark.parametrize(
    ("name", "input", "verdict"),
    [
        ("read_file", {"path": "a.txt"}, "allow"),
        ("write_file", {"path": "a.txt"}, "deny"),
        ("read_file", {"path": ".env"}, "deny"),
        ("bash", {"command": "ls"}, "deny"),
    ],
)
def test_without_anyone_to_ask_asking_becomes_denying(
    root: Path, name: str, input: dict[str, str], verdict: str
) -> None:
    decision = Approvals(root, interactive=False).decide(tool(root, name), input)

    assert decision.verdict == verdict
    if verdict == "deny":
        assert "this run can't ask anyone" in decision.reason


def test_without_anyone_to_ask_grants_made_earlier_still_allow(root: Path) -> None:
    approvals = Approvals(root, interactive=False)
    bash = tool(root, "bash")
    approvals.grant(bash, {"command": "pytest"})

    assert approvals.decide(bash, {"command": "pytest"}) == Decision("allow")
