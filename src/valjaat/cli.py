import argparse
import readline  # noqa: F401  # imported for its side effect: line editing in input()
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Literal, get_args

from rich.console import Console

from valjaat.approvals import Approvals, Decision
from valjaat.loop import Answer, Provider, run_turn
from valjaat.messages import Message, ProviderError, ToolCall, ToolResult, Turn, user
from valjaat.providers.anthropic import AnthropicProvider, Effort
from valjaat.tools import Tool, make_tools

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"
MAX_SHOWN_VALUE = 60
_ANSWERS: dict[str, Answer] = {"y": "yes", "n": "no", "a": "always"}
_DIFF_STYLES = {"+": "green", "-": "red", "@": "cyan"}


def system_prompt(root: Path) -> str:
    # Frozen for the session: no timestamps or anything else that changes between requests.
    return f"""\
You are Valjaat, a coding assistant working with a developer in their terminal.

The working directory is {root}. Your tools can list directories, read files, and create \
and edit files inside it; paths are relative to it. You can also run bash commands there, \
for example to run tests.

The developer approves each change to a file and each command. If they deny one, don't \
retry it unchanged: adapt, or ask them what they want instead.

Look at the relevant code before answering questions about it or changing it. Be direct and \
concise."""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="valjaat", description="A minimal coding agent harness")
    parser.add_argument("--version", action="version", version=f"valjaat {version('valjaat')}")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", choices=get_args(Effort), default=DEFAULT_EFFORT)
    return parser.parse_args(argv)


def _shorten(value: object) -> str:
    text = str(value).replace("\n", "⏎")
    return text if len(text) <= MAX_SHOWN_VALUE else text[: MAX_SHOWN_VALUE - 1] + "…"


def describe_call(call: ToolCall) -> str:
    arguments = " ".join(f"{name}={_shorten(value)}" for name, value in call.input.items())
    return f"{call.name} {arguments}".rstrip()


class TerminalUI:
    def __init__(self, console: Console, read: Callable[[str], str]) -> None:
        self._console = console
        self._read = read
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

    def approve(self, call: ToolCall, decision: Decision, preview: str | None) -> Answer:
        if preview is not None:
            for line in preview.splitlines():
                header = line.startswith(("+++", "---"))
                style = "bold" if header else _DIFF_STYLES.get(line[:1])
                self._console.print(f"  {line}", style=style, markup=False, highlight=False)
        options = "[y]es, [n]o"
        if decision.always_for is not None:
            options += f", [a]lways for {decision.always_for}"
        question = f"  {decision.reason}. Allow? {options}: "
        while True:
            try:
                reply = self._read(question).strip().lower()
            except EOFError:
                return "no"
            answer = _ANSWERS.get(reply[:1])
            if answer is not None and (answer != "always" or decision.always_for is not None):
                return answer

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
    approvals: Approvals,
    read: Callable[[str], str],
    console: Console,
) -> None:
    history: list[Message] = []
    ui = TerminalUI(console, read)
    try:
        while True:
            prompt = read("> ").strip()
            if not prompt:
                continue

            # A failed request leaves history as it is, because history is append-only.
            # The next prompt simply follows it.
            history.append(user(prompt))
            try:
                run_turn(history, provider, tools, approvals, ui)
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
    repl(provider, tools, Approvals(root), input, Console())
