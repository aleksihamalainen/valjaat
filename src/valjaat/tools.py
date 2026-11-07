from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

DEFAULT_READ_LINES = 2000
MAX_LINE_CHARS = 2000
MAX_OUTPUT_CHARS = 50_000
MAX_LIST_ENTRIES = 1000

_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}
_SSH_KEY_NAMES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519"}
_SCHEMA_TYPES: dict[str, type] = {"string": str, "integer": int}


class ToolError(Exception):
    """A tool failed in a way the model should be told about."""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    run: Callable[[dict[str, Any]], str]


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
    return None


def resolve_inside(root: Path, path: str) -> Path:
    # resolve() follows symlinks and collapses "..", and an absolute path replaces root,
    # so this one check covers every way of escaping.
    resolved = (root / path).resolve()
    if not resolved.is_relative_to(root):
        raise ToolError(f"{path} is outside the working directory.")
    return resolved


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


def _resolve_readable(root: Path, path: str) -> Path:
    resolved = resolve_inside(root, path)
    if is_sensitive(root, resolved):
        # Step 3 turns this into an approval prompt.
        raise ToolError(f"{path} may contain secrets, so reading it is not allowed.")
    return resolved


def read_file(root: Path, input: dict[str, Any]) -> str:
    path = _resolve_readable(root, input["path"])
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
    path = _resolve_readable(root, shown_path)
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


READ_FILE = """\
Read a UTF-8 text file in the working directory. Use this to look at code, config and docs \
before answering questions about them or changing them. Each line is prefixed with its line \
number and a tab; the prefix is not part of the file. Reads up to 2000 lines at a time. For \
longer files, the result says which offset to use for the next part."""

LIST_DIR = """\
List the entries of a directory in the working directory, sorted by name. Directories end \
with "/". Use this to find your way around a project before reading files."""


def make_tools(root: Path) -> list[Tool]:
    root = root.resolve()
    return [
        Tool(
            name="read_file",
            description=READ_FILE,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path relative to the working directory",
                    },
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
    ]
