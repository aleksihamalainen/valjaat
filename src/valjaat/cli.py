import argparse
import readline  # noqa: F401  # imported for its side effect: line editing in input()
import sys
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Literal, get_args

from rich.console import Console

from valjaat.approvals import Approvals, Decision
from valjaat.loop import Answer, Outcome, Provider, run_turn
from valjaat.messages import Message, ProviderError, ToolCall, ToolResult, Turn, Usage, user
from valjaat.providers.anthropic import AnthropicProvider, Effort
from valjaat.tools import Tool, make_tools
from valjaat.transcript import Transcript, default_path

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"
MAX_SHOWN_VALUE = 60
_ANSWERS: dict[str, Answer] = {"y": "yes", "n": "no", "a": "always"}
_DIFF_STYLES = {"+": "green", "-": "red", "@": "cyan"}
_EXIT_CODES: dict[Outcome | None, int] = {"done": 0, "interrupted": 130}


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
    parser.add_argument(
        "-p",
        "--prompt",
        help="run this one prompt and exit; without a terminal, anything that asks is denied",
    )
    return parser.parse_args(argv)


def _shorten(value: object) -> str:
    text = str(value).replace("\n", "⏎")
    return text if len(text) <= MAX_SHOWN_VALUE else text[: MAX_SHOWN_VALUE - 1] + "…"


def describe_usage(usage: Usage) -> str:
    # The API counts cached input separately from input_tokens, so the total is the sum.
    total = usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens
    cache = f"{usage.cache_read_tokens:,} read from cache, {usage.cache_write_tokens:,} written"
    return f"[tokens: {total:,} in ({cache}), {usage.output_tokens:,} out]"


def describe_stop(turn: Turn) -> str:
    match turn.stop_reason:
        case "refusal":
            why = f" ({turn.stop_detail})" if turn.stop_detail else ""
            return f"[The model declined{why}. Its reply was discarded. Rephrase to carry on.]"
        case "max_tokens":
            return "[The reply hit the output token limit and was discarded. Ask for less at once.]"
        case reason:
            return f"[The reply stopped early ({reason}) and was discarded.]"


def describe_call(call: ToolCall) -> str:
    arguments = " ".join(f"{name}={_shorten(value)}" for name, value in call.input.items())
    return f"{call.name} {arguments}".rstrip()


class TerminalUI:
    def __init__(self, console: Console, read: Callable[[str], str]) -> None:
        self._console = console
        self._read = read
        # What kind of streamed output, if any, is on the current unfinished line.
        self._open_line: Literal["text", "thinking"] | None = None
        self._turn_usage = Usage()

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
        self.error(describe_stop(turn))

    def on_step_limit(self, max_steps: int) -> None:
        self.error(f"[stopped after {max_steps} steps without finishing]")

    def on_usage(self, usage: Usage) -> None:
        self._turn_usage += usage

    def on_interrupt(self) -> None:
        self.error("[interrupted]")

    def error(self, message: str) -> None:
        self._start(None)
        self._console.print(message, style="red", markup=False, highlight=False)

    def end_turn(self) -> None:
        self._start(None)
        if self._turn_usage != Usage():
            shown = describe_usage(self._turn_usage)
            self._console.print(shown, style="dim", markup=False, highlight=False)
        self._turn_usage = Usage()


def take_turn(
    history: list[Message],
    provider: Provider,
    tools: Sequence[Tool],
    approvals: Approvals,
    ui: TerminalUI,
    transcript: Transcript | None,
) -> Outcome | None:
    """Run one user turn and report how it ended. None means the request failed."""
    try:
        return run_turn(history, provider, tools, approvals, ui)
    except ProviderError as error:
        # A failed request leaves history as it is, because history is append-only.
        # The next prompt simply follows it.
        ui.error(str(error))
        return None
    finally:
        ui.end_turn()
        if transcript is not None:
            transcript.sync(history)


def repl(
    provider: Provider,
    tools: Sequence[Tool],
    approvals: Approvals,
    read: Callable[[str], str],
    console: Console,
    transcript: Transcript | None = None,
) -> None:
    history: list[Message] = []
    ui = TerminalUI(console, read)
    try:
        while True:
            prompt = read("> ").strip()
            if prompt:
                history.append(user(prompt))
                take_turn(history, provider, tools, approvals, ui, transcript)
    except EOFError, KeyboardInterrupt:
        # Ctrl-C mid-turn only ends the turn. At the prompt, it ends the session.
        console.out("")


def run_once(
    prompt: str,
    provider: Provider,
    tools: Sequence[Tool],
    approvals: Approvals,
    read: Callable[[str], str],
    console: Console,
    transcript: Transcript | None = None,
) -> int:
    """Run a single prompt and return the exit code: 0 only if the model finished."""
    ui = TerminalUI(console, read)
    outcome = take_turn([user(prompt)], provider, tools, approvals, ui, transcript)
    return _EXIT_CODES.get(outcome, 1)


def main() -> None:
    args = parse_args()
    root = Path.cwd().resolve()
    tools = make_tools(root)
    system = system_prompt(root)
    provider = AnthropicProvider(args.model, args.effort, system, tools)
    setup = {
        "model": args.model,
        "effort": args.effort,
        "system": system,
        "tools": [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in tools
        ],
    }
    transcript = Transcript(default_path(), provider, setup)
    # With -p and no terminal there is no one to answer a prompt, so asking means denying.
    approvals = Approvals(root, interactive=args.prompt is None or sys.stdin.isatty())
    console = Console()
    try:
        if args.prompt is not None:
            code = run_once(args.prompt, transcript, tools, approvals, input, console, transcript)
            sys.exit(code)
        console.print(f"Transcript: {transcript.path}", style="dim", markup=False, highlight=False)
        repl(transcript, tools, approvals, input, console, transcript)
    finally:
        transcript.close()
