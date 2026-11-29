import io
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from rich.console import Console

from valjaat.approvals import Approvals, Decision
from valjaat.cli import TerminalUI, describe_stop, parse_args, repl, run_once
from valjaat.messages import (
    OpaqueBlock,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
    Turn,
    Usage,
    assistant,
    user,
)
from valjaat.tools import make_tools
from valjaat.transcript import Transcript


def scripted_input(*lines: str) -> Callable[[str], str]:
    remaining = list(lines)

    def read(prompt: str) -> str:
        if not remaining:
            raise EOFError
        return remaining.pop(0)

    return read


def console(width: int = 80) -> Console:
    return Console(file=io.StringIO(), width=width)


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

    assert (args.model, args.effort, args.prompt) == ("claude-sonnet-5-5", "medium", None)


def test_prompt_flag() -> None:
    assert parse_args(["-p", "fix it"]).prompt == "fix it"


def test_repl_sends_whole_history_each_turn(fake_provider) -> None:
    provider = fake_provider([Turn([TextBlock("one")], "end_turn")] * 2)

    repl(provider, [], Approvals(Path.cwd()), scripted_input("first", "second"), console())

    reply = assistant([TextBlock("one")])
    assert provider.requests == [[user("first")], [user("first"), reply, user("second")]]


def test_repl_puts_the_reply_on_its_own_line_after_thinking(fake_provider) -> None:
    blocks = [OpaqueBlock({"thinking": "hmm"}), TextBlock("Hello")]
    target = console()

    repl(
        fake_provider([Turn(blocks, "end_turn")]),
        [],
        Approvals(Path.cwd()),
        scripted_input("hi"),
        target,
    )

    assert "hmm\nHello\n" in output(target)


def test_repl_skips_blank_lines(fake_provider) -> None:
    provider = fake_provider([])

    repl(provider, [], Approvals(Path.cwd()), scripted_input("", "   "), console())

    assert provider.requests == []


def test_repl_survives_a_failed_request_and_keeps_history(fake_provider) -> None:
    provider = fake_provider([ProviderError("Rate limited."), Turn([TextBlock("ok")], "end_turn")])
    target = console()

    repl(provider, [], Approvals(Path.cwd()), scripted_input("first", "second"), target)

    assert "Rate limited." in output(target)
    assert provider.requests[1] == [user("first"), user("second")]


def test_repl_discards_an_incomplete_reply(fake_provider) -> None:
    provider = fake_provider(
        [Turn([TextBlock("partial")], "refusal"), Turn([TextBlock("ok")], "end_turn")]
    )
    target = console()

    repl(provider, [], Approvals(Path.cwd()), scripted_input("first", "second"), target)

    assert "The model declined. Its reply was discarded." in output(target)
    assert provider.requests[1] == [user("first"), user("second")]


def test_repl_exits_cleanly_on_ctrl_c(fake_provider) -> None:
    def interrupted(prompt: str) -> str:
        raise KeyboardInterrupt

    repl(fake_provider([]), [], Approvals(Path.cwd()), interrupted, console())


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

    repl(provider, make_tools(tmp_path), Approvals(tmp_path), scripted_input("read it"), target)

    assert output(target) == (
        "Looking.\n"
        "→ read_file path=a.py\n"
        "  ✓ 2 lines\n"
        "→ read_file path=b\n"
        "  ✗ No such file: b\n"
        "Done\n\n"  # the final newline is from leaving the REPL
    )


def test_approve_shows_the_diff_and_asks_again_until_it_understands() -> None:
    target = console()
    prompts: list[str] = []
    replies = ["maybe", "A"]

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return replies.pop(0)

    call = ToolCall("t1", "write_file", {"path": "a.txt", "content": "new"})
    diff = "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new"

    decision = Decision("ask", "write_file changes files", "write_file")

    answer = TerminalUI(target, read).approve(call, decision, diff)

    assert answer == "always"
    assert output(target) == "".join(f"  {line}\n" for line in diff.splitlines())
    question = "  write_file changes files. Allow? [y]es, [n]o, [a]lways for write_file: "
    assert prompts == [question] * 2


def test_approve_does_not_accept_always_when_it_is_not_offered() -> None:
    replies = ["a", "y"]
    prompts: list[str] = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return replies.pop(0)

    call = ToolCall("t1", "read_file", {"path": ".env"})
    decision = Decision("ask", ".env may contain secrets")

    assert TerminalUI(console(), read).approve(call, decision, None) == "yes"
    assert prompts == ["  .env may contain secrets. Allow? [y]es, [n]o: "] * 2


def test_approve_says_what_always_covers_for_a_command() -> None:
    prompts: list[str] = []

    def read(prompt: str) -> str:
        prompts.append(prompt)
        return "y"

    call = ToolCall("t1", "bash", {"command": "pytest"})
    decision = Decision("ask", "bash runs a command", "this exact command")
    target = console()

    assert TerminalUI(target, read).approve(call, decision, "$ pytest") == "yes"
    assert output(target) == "  $ pytest\n"
    options = "[y]es, [n]o, [a]lways for this exact command"
    assert prompts == [f"  bash runs a command. Allow? {options}: "]


def test_approve_treats_end_of_input_as_no() -> None:
    def closed(prompt: str) -> str:
        raise EOFError

    call = ToolCall("t1", "write_file", {"path": "a.txt", "content": ""})

    assert TerminalUI(console(), closed).approve(call, Decision("ask", "x"), None) == "no"


def test_long_tool_arguments_are_shortened(fake_provider, tmp_path: Path) -> None:
    write = ToolCall("t1", "write_file", {"path": "a.txt", "content": "line\n" * 50})
    provider = fake_provider([Turn([write], "tool_use"), Turn([TextBlock("Done")], "end_turn")])
    target = console(width=200)

    repl(provider, make_tools(tmp_path), Approvals(tmp_path), scripted_input("go", "y"), target)

    shown = output(target).splitlines()[0]
    assert shown.startswith("→ write_file path=a.txt content=line⏎line⏎")
    assert shown.endswith("…")
    assert (tmp_path / "a.txt").exists()


@pytest.mark.parametrize(
    ("turn", "expected"),
    [
        (
            Turn([], "refusal", stop_detail="cyber: looks like malware"),
            "[The model declined (cyber: looks like malware). Its reply was discarded. "
            "Rephrase to carry on.]",
        ),
        (
            Turn([], "max_tokens"),
            "[The reply hit the output token limit and was discarded. Ask for less at once.]",
        ),
        (Turn([], "pause_turn"), "[The reply stopped early (pause_turn) and was discarded.]"),
    ],
)
def test_stop_messages_say_why_and_what_next(turn: Turn, expected: str) -> None:
    assert describe_stop(turn) == expected


def test_token_counts_are_summed_over_the_turn(fake_provider) -> None:
    ask = Turn([ToolCall("t1", "list_dir", {})], "tool_use", Usage(100, 10, 1000, 50))
    done = Turn([TextBlock("ok")], "end_turn", Usage(200, 20, 1100, 0))
    target = console(width=200)

    repl(
        fake_provider([ask, done]),
        make_tools(Path.cwd()),
        Approvals(Path.cwd()),
        scripted_input("go"),
        target,
    )

    expected = "[tokens: 2,450 in (2,100 read from cache, 50 written), 30 out]"
    assert expected in output(target)


def test_ctrl_c_mid_turn_returns_to_the_prompt(fake_provider) -> None:
    provider = fake_provider([KeyboardInterrupt(), Turn([TextBlock("ok")], "end_turn")])
    target = console()

    repl(provider, [], Approvals(Path.cwd()), scripted_input("first", "second"), target)

    assert "[interrupted]" in output(target)
    assert provider.requests[1] == [user("first"), user("second")]


@pytest.mark.parametrize(
    ("last", "code"),
    [
        (Turn([TextBlock("done")], "end_turn"), 0),
        (Turn([], "refusal"), 1),
        (ProviderError("Rate limited."), 1),
        (KeyboardInterrupt(), 130),
    ],
)
def test_run_once_exit_code_says_whether_the_model_finished(
    last: Turn | BaseException, code: int, fake_provider
) -> None:
    provider = fake_provider([last])

    assert run_once("go", provider, [], Approvals(Path.cwd()), scripted_input(), console()) == code


def test_run_once_without_a_terminal_denies_instead_of_asking(
    fake_provider, tmp_path: Path
) -> None:
    write = ToolCall("t1", "write_file", {"path": "a.txt", "content": "x"})
    provider = fake_provider([Turn([write], "tool_use"), Turn([TextBlock("ok")], "end_turn")])

    def no_one_there(prompt: str) -> str:
        raise AssertionError("asked for input")

    approvals = Approvals(tmp_path, interactive=False)
    code = run_once("go", provider, make_tools(tmp_path), approvals, no_one_there, console())

    assert code == 0
    [result] = provider.requests[1][-1].content
    assert isinstance(result, ToolResult) and result.is_error
    assert "can't ask anyone" in result.content
    assert not (tmp_path / "a.txt").exists()


def test_the_transcript_gets_the_whole_session(fake_provider, tmp_path: Path) -> None:
    provider = fake_provider([Turn([TextBlock("hi")], "end_turn")])
    transcript = Transcript(tmp_path / "t.jsonl", provider, {"model": "m"})

    repl(transcript, [], Approvals(tmp_path), scripted_input("hello"), console(), transcript)
    transcript.close()

    lines = (tmp_path / "t.jsonl").read_text().splitlines()
    assert [json.loads(line)["type"] for line in lines] == [
        "session",
        "message",
        "reply",
        "message",
    ]
