import contextlib
import difflib
import os
import signal
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any, Literal

DEFAULT_READ_LINES = 2000
MAX_LINE_CHARS = 2000
MAX_OUTPUT_CHARS = 50_000
MAX_LIST_ENTRIES = 1000
DEFAULT_TIMEOUT_S = 120
MAX_TIMEOUT_S = 600
# How long to keep reading after a kill. A process that left the group can hold the pipe open.
KILL_GRACE_S = 5

_SCHEMA_TYPES: dict[str, type] = {"string": str, "integer": int}


class ToolError(Exception):
    """A tool failed in a way the model should be told about."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    run: Callable[[dict[str, Any]], str]
    # Read and write tools are file tools: they take a "path" input, which approvals check.
    # Command tools take a "command" input instead.
    kind: Literal["read", "write", "command"] = "read"
    # Shows what run() would do, without doing it. Used in approval prompts.
    preview: Callable[[dict[str, Any]], str] | None = None


def validate(schema: dict[str, Any], value: dict[str, Any]) -> str | None:
    """Check input against the small JSON Schema subset our tools use. Returns the problem.

    Eager input streaming turns off the API's own validation, so this is the only check.
    """
    properties: dict[str, Any] = schema["properties"]
    for name in schema.get("required", []):
        if name not in value:
            return f"missing required field '{name}'"
    for name, field_value in value.items():
        spec = properties.get(name)
        if spec is None:
            return f"unknown field '{name}'"
        # bool is a subclass of int, so True would otherwise pass as an integer.
        if isinstance(field_value, bool) or not isinstance(
            field_value, _SCHEMA_TYPES[spec["type"]]
        ):
            return f"'{name}' must be of type {spec['type']}"
        if "minimum" in spec and field_value < spec["minimum"]:
            return f"'{name}' must be at least {spec['minimum']}"
        if "maximum" in spec and field_value > spec["maximum"]:
            return f"'{name}' must be at most {spec['maximum']}"
    return None


def resolve_inside(root: Path, path: str) -> Path:
    # resolve() follows symlinks and collapses "..", and an absolute path replaces root,
    # so this one check covers every way of escaping.
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ToolError(f"{path} is outside the working directory.")
    return resolved


def read_file(root: Path, input: dict[str, Any]) -> str:
    path = resolve_inside(root, input["path"])
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise ToolError(f"No such file: {input['path']}") from error
    except IsADirectoryError as error:
        raise ToolError(f"{input['path']} is a directory. Use list_dir instead.") from error
    except UnicodeDecodeError as error:
        raise ToolError(f"{input['path']} is not a UTF-8 text file.") from error
    except OSError as error:
        raise ToolError(f"Could not read {input['path']}: {error.strerror}") from error

    lines = text.splitlines()
    if not lines:
        return "[empty file]"
    offset: int = input.get("offset", 1)
    limit: int = input.get("limit", DEFAULT_READ_LINES)
    if offset > len(lines):
        raise ToolError(f"offset {offset} is past the end. The file has {len(lines)} lines.")

    shown: list[str] = []
    size = 0
    for number in range(offset, min(offset + limit, len(lines) + 1)):
        line = lines[number - 1]
        if len(line) > MAX_LINE_CHARS:
            line = line[:MAX_LINE_CHARS] + " [line truncated]"
        numbered = f"{number:6}\t{line}"
        if size + len(numbered) > MAX_OUTPUT_CHARS:
            break
        shown.append(numbered)
        size += len(numbered) + 1

    last = offset + len(shown) - 1
    output = "\n".join(shown)
    if last < len(lines):
        output += (
            f"\n[showing lines {offset}-{last} of {len(lines)}. "
            f"Use offset={last + 1} to read more.]"
        )
    return output


def list_dir(root: Path, input: dict[str, Any]) -> str:
    shown_path = input.get("path", ".")
    path = resolve_inside(root, shown_path)
    try:
        children = sorted(path.iterdir(), key=lambda child: child.name)
    except FileNotFoundError as error:
        raise ToolError(f"No such directory: {shown_path}") from error
    except NotADirectoryError as error:
        raise ToolError(f"{shown_path} is a file. Use read_file instead.") from error
    except OSError as error:
        raise ToolError(f"Could not list {shown_path}: {error.strerror}") from error

    if not children:
        return "[empty directory]"
    entries = [child.name + ("/" if child.is_dir() else "") for child in children]
    output = "\n".join(entries[:MAX_LIST_ENTRIES])
    if len(entries) > MAX_LIST_ENTRIES:
        output += f"\n[showing {MAX_LIST_ENTRIES} of {len(entries)} entries]"
    return output


def _read_for_edit(path: Path, shown: str) -> str | None:
    """The current text of a file, or None if it doesn't exist yet."""
    try:
        # newline="" keeps \r\n as it is, so an edit never rewrites a file's line endings.
        return path.read_text(encoding="utf-8", newline="")
    except FileNotFoundError:
        return None
    except IsADirectoryError as error:
        raise ToolError(f"{shown} is a directory.") from error
    except UnicodeDecodeError as error:
        raise ToolError(f"{shown} is not a UTF-8 text file, so it can't be edited.") from error
    except OSError as error:
        raise ToolError(f"Could not read {shown}: {error.strerror}") from error


def _write(path: Path, shown: str, text: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
    except IsADirectoryError as error:
        raise ToolError(f"{shown} is a directory.") from error
    except OSError as error:
        raise ToolError(f"Could not write {shown}: {error.strerror}") from error


def unified_diff(shown: str, old: str | None, new: str) -> str:
    before = "/dev/null" if old is None else f"a/{shown}"
    lines = difflib.unified_diff(
        (old or "").splitlines(), new.splitlines(), before, f"b/{shown}", lineterm=""
    )
    return "\n".join(lines) or "[no changes]"


def _planned_write(root: Path, input: dict[str, Any]) -> tuple[Path, str | None, str]:
    path = resolve_inside(root, input["path"])
    return path, _read_for_edit(path, input["path"]), input["content"]


def _planned_edit(root: Path, input: dict[str, Any]) -> tuple[Path, str, str]:
    """Check an edit and work out the new text, without writing anything."""
    shown: str = input["path"]
    old_str: str = input["old_str"]
    new_str: str = input["new_str"]
    path = resolve_inside(root, shown)
    if not old_str:
        raise ToolError("old_str is empty. Use write_file to create a file.")
    if old_str == new_str:
        raise ToolError("old_str and new_str are the same, so there is nothing to change.")
    text = _read_for_edit(path, shown)
    if text is None:
        raise ToolError(f"No such file: {shown}. Use write_file to create it.")
    count = text.count(old_str)
    if count == 0:
        raise ToolError(
            f"old_str was not found in {shown}. Read the file again and copy the text "
            "exactly, including whitespace and indentation."
        )
    if count > 1:
        raise ToolError(
            f"old_str appears {count} times in {shown}. "
            "Include more of the surrounding lines so it matches exactly once."
        )
    return path, text, text.replace(old_str, new_str)


def preview_write(root: Path, input: dict[str, Any]) -> str:
    _, old, new = _planned_write(root, input)
    return unified_diff(input["path"], old, new)


def write_file(root: Path, input: dict[str, Any]) -> str:
    path, old, new = _planned_write(root, input)
    _write(path, input["path"], new)
    lines = len(new.splitlines())
    verb = "Created" if old is None else "Overwrote"
    return f"{verb} {input['path']} ({lines} lines)."


def preview_edit(root: Path, input: dict[str, Any]) -> str:
    _, old, new = _planned_edit(root, input)
    return unified_diff(input["path"], old, new)


def edit_file(root: Path, input: dict[str, Any]) -> str:
    path, _, new = _planned_edit(root, input)
    _write(path, input["path"], new)
    return f"Edited {input['path']}."


def command_env() -> dict[str, str]:
    """The environment for commands: ours, minus the API key."""
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)
    return env


def cap_output(text: str) -> str:
    """Keep the start and the end, where commands usually put what matters."""
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    half = MAX_OUTPUT_CHARS // 2
    omitted = len(text) - 2 * half
    return (
        f"{text[:half]}\n[{omitted} characters omitted from the middle. To see them, "
        f"send the output to a file and read it, or filter it.]\n{text[-half:]}"
    )


def _decode(output: bytes) -> str:
    return cap_output(output.decode("utf-8", errors="replace").rstrip("\n"))


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    # The command runs in its own process group, so this also kills anything it started.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)


def bash(root: Path, input: dict[str, Any]) -> str:
    timeout: int = input.get("timeout_s", DEFAULT_TIMEOUT_S)
    with subprocess.Popen(
        ["bash", "-c", input["command"]],
        cwd=root,
        env=command_env(),
        # A command waiting for input would hang until the timeout. This makes it fail fast.
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    ) as process:
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_group(process)
            try:
                output, _ = process.communicate(timeout=KILL_GRACE_S)
            except subprocess.TimeoutExpired as error:
                output = error.output or b""
            shown = _decode(output) or "[no output]"
            message = f"The command timed out after {timeout}s and was killed.\n{shown}"
            raise ToolError(message) from None
        except BaseException:
            # Ctrl-C reaches only our process group, so without this the command keeps running.
            _kill_group(process)
            raise
    code = process.returncode
    status = f"[exit code {code}]" if code >= 0 else f"[killed by signal {-code}]"
    return f"{_decode(output) or '[no output]'}\n{status}"


def preview_bash(input: dict[str, Any]) -> str:
    # The tool call line in the terminal is shortened, so the approval shows the whole command.
    return f"$ {input['command']}"


READ_FILE = """\
Read a UTF-8 text file in the working directory. Use this to look at code, config and docs \
before answering questions about them or changing them. Each line is prefixed with its line \
number and a tab; the prefix is not part of the file. Reads up to 2000 lines at a time. For \
longer files, the result says which offset to use for the next part."""

LIST_DIR = """\
List the entries of a directory in the working directory, sorted by name. Directories end \
with "/". Use this to find your way around a project before reading files."""

WRITE_FILE = """\
Create a file, or replace the whole content of an existing one, in the working directory. \
Missing parent directories are created. Prefer edit_file for changing part of an existing \
file. The developer sees a diff and must approve the write, and may deny it."""

EDIT_FILE = """\
Replace one exact piece of text in an existing file in the working directory. old_str must \
match the file exactly, including whitespace and indentation, and must occur exactly once; \
include surrounding lines to make it unique. Do not include the line-number prefixes from \
read_file. Read the file before editing it. The developer sees a diff and must approve the \
edit, and may deny it."""

BASH = f"""\
Run a bash command in the working directory, for example to run tests, build, use git or \
search with rg. Use read_file, list_dir, write_file and edit_file for files instead. Each \
call starts a new shell, so cd and variables don't carry over. stdin is closed, so \
interactive commands fail: pass flags that make them non-interactive. The result has \
stdout and stderr combined, then the exit code. Long output keeps its start and end and \
says how much was left out. Commands time out after {DEFAULT_TIMEOUT_S} seconds by default. \
The developer sees the command and must approve it, and may deny it."""

_PATH = {"type": "string", "description": "Path relative to the working directory"}


def make_tools(root: Path) -> list[Tool]:
    root = root.resolve()
    return [
        Tool(
            name="read_file",
            description=READ_FILE,
            input_schema={
                "type": "object",
                "properties": {
                    "path": _PATH,
                    "offset": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "First line to read, starting at 1",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Maximum number of lines to read",
                    },
                },
                "required": ["path"],
                "additionalProperties": False,
            },
            run=partial(read_file, root),
        ),
        Tool(
            name="list_dir",
            description=LIST_DIR,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": 'Path relative to the working directory. Defaults to "."',
                    },
                },
                "additionalProperties": False,
            },
            run=partial(list_dir, root),
        ),
        Tool(
            name="write_file",
            description=WRITE_FILE,
            input_schema={
                "type": "object",
                "properties": {
                    "path": _PATH,
                    "content": {"type": "string", "description": "The complete new content"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
            run=partial(write_file, root),
            kind="write",
            preview=partial(preview_write, root),
        ),
        Tool(
            name="edit_file",
            description=EDIT_FILE,
            input_schema={
                "type": "object",
                "properties": {
                    "path": _PATH,
                    "old_str": {"type": "string", "description": "The exact text to replace"},
                    "new_str": {"type": "string", "description": "The text to put in its place"},
                },
                "required": ["path", "old_str", "new_str"],
                "additionalProperties": False,
            },
            run=partial(edit_file, root),
            kind="write",
            preview=partial(preview_edit, root),
        ),
        Tool(
            name="bash",
            description=BASH,
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command to run"},
                    "timeout_s": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_TIMEOUT_S,
                        "description": f"Seconds before the command is killed. "
                        f"Default {DEFAULT_TIMEOUT_S}",
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
            run=partial(bash, root),
            kind="command",
            preview=preview_bash,
        ),
    ]
