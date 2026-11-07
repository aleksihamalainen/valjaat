import argparse
import readline  # noqa: F401  # imported for its side effect: line editing in input()
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Literal, get_args

from rich.console import Console

from valjaat.loop import Provider, run_turn
from valjaat.messages import Message, ProviderError, ToolCall, ToolResult, Turn, user
from valjaat.providers.anthropic import AnthropicProvider, Effort
from valjaat.tools import Tool, make_tools

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"


def system_prompt(root: Path) -> str:
    # Frozen for the session: no timestamps or anything else that changes between requests.
    return f"""\
You are Valjaat, a coding assistant working with a developer in their terminal.

The working directory is {root}. Your tools can list directories and read files inside it; \
paths are relative to it. You cannot edit files or run commands yet.

Look at the relevant code before answering questions about it. Be direct and concise."""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="valjaat", description="A minimal coding agent harness")
    parser.add_argument("--version", action="version", version=f"valjaat {version('valjaat')}")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", choices=get_args(Effort), default=DEFAULT_EFFORT)
    return parser.parse_args(argv)


def describe_call(call: ToolCall) -> str:
    arguments = " ".join(f"{name}={value}" for name, value in call.input.items())
    return f"{call.name} {arguments}".rstrip()


class TerminalUI:
    def __init__(self, console: Console) -> None:
        self._console = console
        # What kind of streamed output, if any, is on the current unfinished line.
        self._open_line: Literal["text", "thinking"] | None = None

    def _start(self, kind: Literal["text", "thinking"] | None) -> None:
        if self._open_line is not None and self._open_line != kind:
            self._console.out("")
        self._open_line = kind

    def on_text(self, text: str) -> None:
        self._start("text")
        self._console.out(text, end="", highlight=False)

    def on_thinking(self, text: str) -> None:
        self._start("thinking")
        self._console.out(text, end="", style="dim", highlight=False)

    def on_tool_call(self, call: ToolCall) -> None:
        self._start(None)
        self._console.print(f"→ {describe_call(call)}", style="cyan", markup=False, highlight=False)

    def on_tool_result(self, call: ToolCall, result: ToolResult) -> None:
        if result.is_error:
            first_line = result.content.splitlines()[0] if result.content else ""
            self._console.print(f"  ✗ {first_line}", style="red", markup=False, highlight=False)
        else:
            lines = len(result.content.splitlines())
            unit = "line" if lines == 1 else "lines"
            self._console.print(f"  ✓ {lines} {unit}", style="dim", markup=False)

    def on_stop(self, turn: Turn) -> None:
        self.error(f"[reply stopped: {turn.stop_reason}]")

    def on_step_limit(self, max_steps: int) -> None:
        self.error(f"[stopped after {max_steps} steps without finishing]")

    def error(self, message: str) -> None:
        self._start(None)
        self._console.print(message, style="red", markup=False, highlight=False)

    def end_turn(self) -> None:
        self._start(None)


def repl(
    provider: Provider,
    tools: Sequence[Tool],
    read: Callable[[], str],
    console: Console,
) -> None:
    history: list[Message] = []
    ui = TerminalUI(console)
    try:
        while True:
            prompt = read().strip()
            if not prompt:
                continue

            # A failed request leaves history as it is, because history is append-only.
            # The next prompt simply follows it.
            history.append(user(prompt))
            try:
                run_turn(history, provider, tools, ui)
            except ProviderError as error:
                ui.error(str(error))
            ui.end_turn()
    except EOFError, KeyboardInterrupt:
        console.out("")


def main() -> None:
    args = parse_args()
    root = Path.cwd().resolve()
    tools = make_tools(root)
    provider = AnthropicProvider(args.model, args.effort, system_prompt(root), tools)
    repl(provider, tools, lambda: input("> "), Console())
