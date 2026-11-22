import os
import time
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


def write(root: Path, **input: Any) -> str:
    return tool(root, "write_file").run(input)


def edit(root: Path, **input: Any) -> str:
    return tool(root, "edit_file").run(input)


def bash(root: Path, command: str, **input: Any) -> str:
    return tool(root, "bash").run({"command": command, **input})


def preview(root: Path, name: str, **input: Any) -> str:
    preview = tool(root, name).preview
    assert preview is not None
    return preview(input)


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
def test_validate_read_file(value: dict[str, Any], problem: str | None) -> None:
    assert validate(READ_SCHEMA, value) == problem


def test_validate_checks_the_maximum() -> None:
    schema = tool(Path("."), "bash").input_schema

    assert validate(schema, {"command": "ls", "timeout_s": 600}) is None
    assert (
        validate(schema, {"command": "ls", "timeout_s": 601}) == "'timeout_s' must be at most 600"
    )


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
    [("missing", "No such directory"), ("a.txt", "is a file")],
)
def test_list_dir_errors(tmp_path: Path, path: str, message: str) -> None:
    (tmp_path / "a.txt").write_text("")

    with pytest.raises(ToolError, match=message):
        list_dir(tmp_path, path=path)


def test_list_dir_cannot_escape(project: Path) -> None:
    with pytest.raises(ToolError, match="outside the working directory"):
        list_dir(project, path="..")


def test_write_file_creates_a_file_and_its_parents(tmp_path: Path) -> None:
    assert write(tmp_path, path="pkg/new.py", content="a\nb\n") == "Created pkg/new.py (2 lines)."
    assert (tmp_path / "pkg/new.py").read_text() == "a\nb\n"


def test_write_file_overwrites(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("old")

    assert write(tmp_path, path="a.txt", content="new") == "Overwrote a.txt (1 lines)."
    assert (tmp_path / "a.txt").read_text() == "new"


def test_write_file_preview_shows_a_diff_and_writes_nothing(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("keep\nold\n")

    diff = preview(tmp_path, "write_file", path="a.txt", content="keep\nnew\n")

    assert diff.splitlines() == [
        "--- a/a.txt",
        "+++ b/a.txt",
        "@@ -1,2 +1,2 @@",
        " keep",
        "-old",
        "+new",
    ]
    assert (tmp_path / "a.txt").read_text() == "keep\nold\n"


def test_write_file_preview_of_a_new_file(tmp_path: Path) -> None:
    diff = preview(tmp_path, "write_file", path="new.txt", content="hi\n")

    assert diff.splitlines()[:2] == ["--- /dev/null", "+++ b/new.txt"]
    assert not (tmp_path / "new.txt").exists()


@pytest.mark.parametrize("name", ["write_file", "edit_file"])
def test_writing_tools_cannot_escape(project: Path, name: str) -> None:
    input = {"path": "../secret.txt", "content": "x", "old_str": "outside", "new_str": "x"}
    input = {k: v for k, v in input.items() if k in tool(project, name).input_schema["properties"]}

    with pytest.raises(ToolError, match="outside the working directory"):
        tool(project, name).run(input)
    assert (project.parent / "secret.txt").read_text() == "outside"


def test_write_file_to_a_directory_fails(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()

    with pytest.raises(ToolError, match="is a directory"):
        write(tmp_path, path="d", content="x")


def test_edit_file_replaces_a_unique_match(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\ny = 2\n")

    assert edit(tmp_path, path="a.py", old_str="y = 2", new_str="y = 3") == "Edited a.py."
    assert (tmp_path / "a.py").read_text() == "x = 1\ny = 3\n"


def test_edit_file_preview_shows_a_diff_and_writes_nothing(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n")

    diff = preview(tmp_path, "edit_file", path="a.py", old_str="1", new_str="2")

    assert diff.splitlines()[-2:] == ["-x = 1", "+x = 2"]
    assert (tmp_path / "a.py").read_text() == "x = 1\n"


@pytest.mark.parametrize(
    ("old_str", "new_str", "message"),
    [
        ("z = 9", "z = 0", "old_str was not found in a.py"),
        ("= 1", "= 3", "old_str appears 2 times in a.py"),
        ("", "x", "old_str is empty"),
        ("x = 1", "x = 1", "nothing to change"),
    ],
)
def test_edit_file_needs_exactly_one_match(
    tmp_path: Path, old_str: str, new_str: str, message: str
) -> None:
    (tmp_path / "a.py").write_text("x = 1\ny = 1\n")

    with pytest.raises(ToolError, match=message):
        edit(tmp_path, path="a.py", old_str=old_str, new_str=new_str)
    assert (tmp_path / "a.py").read_text() == "x = 1\ny = 1\n"


def test_edit_file_needs_an_existing_file(tmp_path: Path) -> None:
    with pytest.raises(ToolError, match="Use write_file to create it"):
        edit(tmp_path, path="nope.py", old_str="a", new_str="b")


def test_edit_file_keeps_windows_line_endings(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_bytes(b"one\r\ntwo\r\n")

    edit(tmp_path, path="a.txt", old_str="two", new_str="three")

    assert (tmp_path / "a.txt").read_bytes() == b"one\r\nthree\r\n"


def test_bash_reports_output_and_exit_code(tmp_path: Path) -> None:
    assert bash(tmp_path, "echo out; echo err >&2") == "out\nerr\n[exit code 0]"
    assert bash(tmp_path, "exit 3") == "[no output]\n[exit code 3]"


def test_bash_runs_in_the_working_directory(tmp_path: Path) -> None:
    assert bash(tmp_path, "pwd") == f"{tmp_path.resolve()}\n[exit code 0]"


def test_bash_has_no_stdin(tmp_path: Path) -> None:
    # With stdin inherited, cat would wait for input until the timeout.
    assert bash(tmp_path, "cat", timeout_s=5) == "[no output]\n[exit code 0]"


def test_bash_hides_the_api_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("VALJAAT_TEST", "kept")

    output = bash(tmp_path, "env")

    assert "sk-secret" not in output
    assert "VALJAAT_TEST=kept" in output


def test_bash_timeout_kills_the_command_and_its_children(tmp_path: Path) -> None:
    # The child writes its pid and waits; the shell waits for it, so both outlive the timeout.
    with pytest.raises(ToolError, match="timed out after 1s") as error:
        bash(tmp_path, "echo started; sleep 60 & echo $! > pid; wait", timeout_s=1)

    assert "started" in str(error.value)
    child = int((tmp_path / "pid").read_text())
    assert not _alive(child)


def _alive(pid: int) -> bool:
    # The killed child is reaped by init, which can take a moment.
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        time.sleep(0.05)
    return True


def test_bash_caps_output_but_keeps_both_ends(tmp_path: Path) -> None:
    output = bash(
        tmp_path, f"echo first; head -c {MAX_OUTPUT_CHARS} /dev/zero | tr '\\0' x; echo; echo last"
    )

    assert len(output) < MAX_OUTPUT_CHARS + 200
    assert output.startswith("first\n")
    assert output.endswith("last\n[exit code 0]")
    assert "characters omitted from the middle" in output


def test_bash_replaces_bytes_that_are_not_utf8(tmp_path: Path) -> None:
    assert bash(tmp_path, r"printf 'a\xffb'") == "a\ufffdb\n[exit code 0]"


def test_bash_preview_shows_the_whole_command(tmp_path: Path) -> None:
    assert (
        preview(tmp_path, "bash", command="pytest -q\n&& echo done") == "$ pytest -q\n&& echo done"
    )
