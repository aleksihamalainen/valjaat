from pathlib import Path
from typing import Any

import pytest

from valjaat.tools import (
    MAX_LIST_ENTRIES,
    MAX_OUTPUT_CHARS,
    Tool,
    ToolError,
    make_tools,
    validate,
)


def tool(root: Path, name: str) -> Tool:
    return next(t for t in make_tools(root) if t.name == name)


def read(root: Path, **input: Any) -> str:
    return tool(root, "read_file").run(input)


def list_dir(root: Path, **input: Any) -> str:
    return tool(root, "list_dir").run(input)


READ_SCHEMA = tool(Path("."), "read_file").input_schema


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ({"path": "a"}, None),
        ({"path": "a", "offset": 3, "limit": 1}, None),
        ({}, "missing required field 'path'"),
        ({"path": 1}, "'path' must be of type string"),
        ({"path": "a", "offset": "3"}, "'offset' must be of type integer"),
        ({"path": "a", "offset": True}, "'offset' must be of type integer"),
        ({"path": "a", "offset": 0}, "'offset' must be at least 1"),
        ({"path": "a", "extra": 1}, "unknown field 'extra'"),
    ],
)
def test_validate(value: dict[str, Any], problem: str | None) -> None:
    assert validate(READ_SCHEMA, value) == problem


def test_read_file_numbers_lines(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("one\ntwo\n")

    assert read(tmp_path, path="a.py") == "     1\tone\n     2\ttwo"


def test_read_file_offset_and_limit_say_where_to_continue(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("\n".join(f"line {n}" for n in range(1, 11)))

    output = read(tmp_path, path="a.txt", offset=3, limit=2)

    assert output == (
        "     3\tline 3\n     4\tline 4\n[showing lines 3-4 of 10. Use offset=5 to read more.]"
    )


def test_read_file_caps_total_output(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_text(("x" * 999 + "\n") * 200)

    output = read(tmp_path, path="big.txt")

    assert len(output) < MAX_OUTPUT_CHARS + 200
    assert "Use offset=" in output.splitlines()[-1]


def test_read_file_truncates_very_long_lines(tmp_path: Path) -> None:
    (tmp_path / "min.js").write_text("x" * 100_000)

    assert read(tmp_path, path="min.js").endswith(" [line truncated]")


def test_read_file_reports_empty_file(tmp_path: Path) -> None:
    (tmp_path / "empty").write_text("")

    assert read(tmp_path, path="empty") == "[empty file]"


def test_read_file_rejects_offset_past_end(tmp_path: Path) -> None:
    (tmp_path / "a").write_text("one\n")

    with pytest.raises(ToolError, match="has 1 lines"):
        read(tmp_path, path="a", offset=5)


@pytest.mark.parametrize(
    ("setup", "path", "message"),
    [
        (lambda root: None, "missing.py", "No such file"),
        (lambda root: (root / "d").mkdir(), "d", "is a directory"),
        (lambda root: (root / "b.bin").write_bytes(b"\xff\xfe\x00"), "b.bin", "not a UTF-8"),
    ],
)
def test_read_file_errors(tmp_path: Path, setup: Any, path: str, message: str) -> None:
    setup(tmp_path)

    with pytest.raises(ToolError, match=message):
        read(tmp_path, path=path)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project directory with a secret file next to it, outside the project."""
    root = tmp_path / "project"
    root.mkdir()
    (tmp_path / "secret.txt").write_text("outside")
    return root


@pytest.mark.parametrize("path", ["../secret.txt", "sub/../../secret.txt"])
def test_dotdot_cannot_escape(project: Path, path: str) -> None:
    with pytest.raises(ToolError, match="outside the working directory"):
        read(project, path=path)


def test_absolute_path_cannot_escape(project: Path) -> None:
    with pytest.raises(ToolError, match="outside the working directory"):
        read(project, path=str(project.parent / "secret.txt"))


def test_symlink_cannot_escape(project: Path) -> None:
    (project / "link").symlink_to(project.parent / "secret.txt")

    with pytest.raises(ToolError, match="outside the working directory"):
        read(project, path="link")


def test_absolute_path_inside_is_allowed(project: Path) -> None:
    (project / "a").write_text("hi")

    assert read(project, path=str(project / "a")) == "     1\thi"


@pytest.mark.parametrize(
    "path", [".env", ".env.local", "config/server.pem", "id_ed25519", ".git/config"]
)
def test_secret_files_are_refused(tmp_path: Path, path: str) -> None:
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("SECRET=1")

    with pytest.raises(ToolError, match="may contain secrets"):
        read(tmp_path, path=path)


def test_symlink_to_a_secret_is_refused(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "harmless.txt").symlink_to(tmp_path / ".env")

    with pytest.raises(ToolError, match="may contain secrets"):
        read(tmp_path, path="harmless.txt")


def test_list_dir_sorts_and_marks_directories(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "b.txt").write_text("")
    (tmp_path / "a.txt").write_text("")

    assert list_dir(tmp_path) == "a.txt\nb.txt\nsrc/"
    assert list_dir(tmp_path, path="src") == "[empty directory]"


def test_list_dir_caps_entries(tmp_path: Path) -> None:
    for n in range(MAX_LIST_ENTRIES + 5):
        (tmp_path / f"f{n:05}").write_text("")

    output = list_dir(tmp_path)

    assert output.endswith(f"[showing {MAX_LIST_ENTRIES} of {MAX_LIST_ENTRIES + 5} entries]")


@pytest.mark.parametrize(
    ("path", "message"),
    [("missing", "No such directory"), ("a.txt", "is a file"), (".git", "may contain secrets")],
)
def test_list_dir_errors(tmp_path: Path, path: str, message: str) -> None:
    (tmp_path / "a.txt").write_text("")
    (tmp_path / ".git").mkdir()

    with pytest.raises(ToolError, match=message):
        list_dir(tmp_path, path=path)


def test_list_dir_cannot_escape(project: Path) -> None:
    with pytest.raises(ToolError, match="outside the working directory"):
        list_dir(project, path="..")
