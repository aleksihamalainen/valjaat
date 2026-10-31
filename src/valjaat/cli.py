import argparse
import readline  # noqa: F401  # imported for its side effect: line editing in input()
from collections.abc import Callable, Sequence
from importlib.metadata import version
from typing import get_args

from rich.console import Console

from valjaat.loop import Provider
from valjaat.messages import Message, ProviderError, assistant, user
from valjaat.providers.anthropic import AnthropicProvider, Effort

DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_EFFORT = "medium"

SYSTEM_PROMPT = """\
You are Valjaat, a coding assistant working with a developer in their terminal. \
Be direct and concise."""


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="valjaat", description="A minimal coding agent harness")
    parser.add_argument("--version", action="version", version=f"valjaat {version('valjaat')}")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--effort", choices=get_args(Effort), default=DEFAULT_EFFORT)
    return parser.parse_args(argv)


def repl(provider: Provider, read: Callable[[], str], console: Console) -> None:
    history: list[Message] = []
    thinking = False

    def show_text(text: str) -> None:
        nonlocal thinking
        if thinking:
            console.out("")
            thinking = False
        console.out(text, end="", highlight=False)

    def show_thinking(text: str) -> None:
        nonlocal thinking
        thinking = True
        console.out(text, end="", style="dim", highlight=False)

    try:
        while True:
            prompt = read().strip()
            if not prompt:
                continue

            # A failed request leaves this message in place, because history is append-only.
            history.append(user(prompt))
            try:
                turn = provider.complete(history, show_text, show_thinking)
            except ProviderError as error:
                console.print(f"\n{error}", style="red", markup=False)
                continue

            console.out("")
            if turn.incomplete:
                console.print(f"[reply stopped: {turn.stop_reason}]", style="red", markup=False)
                continue
            history.append(assistant(turn.blocks))
    except EOFError, KeyboardInterrupt:
        console.out("")


def main() -> None:
    args = parse_args()
    provider = AnthropicProvider(args.model, args.effort, SYSTEM_PROMPT)
    repl(provider, lambda: input("> "), Console())
