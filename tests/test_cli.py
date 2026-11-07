import io
from collections.abc import Callable
from pathlib import Path

import pytest
from rich.console import Console

from valjaat.cli import parse_args, repl
from valjaat.messages import (
    OpaqueBlock,
    ProviderError,
    TextBlock,
    ToolCall,
    Turn,
    assistant,
    user,
)
from valjaat.tools import make_tools


def scripted_input(*lines: str) -> Callable[[], str]:
    remaining = list(lines)

    def read() -> str:
        if not remaining:
            raise EOFError
        return remaining.pop(0)

    return read


def console() -> Console:
    return Console(file=io.StringIO())


def output(target: Console) -> str:
    assert isinstance(target.file, io.StringIO)
    return target.file.getvalue()


def test_version_flag_prints_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        parse_args(["--version"])

    assert exit_info.value.code == 0
    assert capsys.readouterr().out.startswith("valjaat ")


def test_model_and_effort_defaults() -> None:
    args = parse_args([])

    assert (args.model, args.effort) == ("claude-sonnet-5-5", "medium")


def test_repl_sends_whole_history_each_turn(fake_provider) -> None:
    provider = fake_provider([Turn([TextBlock("one")], "end_turn")] * 2)

    repl(provider, [], scripted_input("first", "second"), console())

    reply = assistant([TextBlock("one")])
    assert provider.requests == [[user("first")], [user("first"), reply, user("second")]]


def test_repl_puts_the_reply_on_its_own_line_after_thinking(fake_provider) -> None:
    blocks = [OpaqueBlock({"thinking": "hmm"}), TextBlock("Hello")]
    target = console()

    repl(fake_provider([Turn(blocks, "end_turn")]), [], scripted_input("hi"), target)

    assert "hmm\nHello\n" in output(target)


def test_repl_skips_blank_lines(fake_provider) -> None:
    provider = fake_provider([])

    repl(provider, [], scripted_input("", "   "), console())

    assert provider.requests == []


def test_repl_survives_a_failed_request_and_keeps_history(fake_provider) -> None:
    provider = fake_provider([ProviderError("Rate limited."), Turn([TextBlock("ok")], "end_turn")])
    target = console()

    repl(provider, [], scripted_input("first", "second"), target)

    assert "Rate limited." in output(target)
    assert provider.requests[1] == [user("first"), user("second")]


def test_repl_discards_an_incomplete_reply(fake_provider) -> None:
    provider = fake_provider(
        [Turn([TextBlock("partial")], "refusal"), Turn([TextBlock("ok")], "end_turn")]
    )
    target = console()

    repl(provider, [], scripted_input("first", "second"), target)

    assert "reply stopped: refusal" in output(target)
    assert provider.requests[1] == [user("first"), user("second")]


def test_repl_exits_cleanly_on_ctrl_c(fake_provider) -> None:
    def interrupted() -> str:
        raise KeyboardInterrupt

    repl(fake_provider([]), [], interrupted, console())


def test_repl_shows_tool_calls_and_results(fake_provider, tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("one\ntwo\n")
    calls = [
        ToolCall("t1", "read_file", {"path": "a.py"}),
        ToolCall("t2", "read_file", {"path": "b"}),
    ]
    provider = fake_provider(
        [Turn([TextBlock("Looking."), *calls], "tool_use"), Turn([TextBlock("Done")], "end_turn")]
    )
    target = console()

    repl(provider, make_tools(tmp_path), scripted_input("read it"), target)

    assert output(target) == (
        "Looking.\n"
        "→ read_file path=a.py\n"
        "  ✓ 2 lines\n"
        "→ read_file path=b\n"
        "  ✗ No such file: b\n"
        "Done\n\n"  # the final newline is from leaving the REPL
    )
