import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from valjaat.approvals import Approvals, Decision
from valjaat.cli import system_prompt
from valjaat.loop import INTERRUPTED_PENDING, INTERRUPTED_RUNNING, Answer, run_turn
from valjaat.messages import (
    Message,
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
from valjaat.providers.anthropic import AnthropicProvider
from valjaat.tools import Tool, make_tools

EXAMPLE = Path(__file__).parent.parent / "examples" / "buggy_calc"


@dataclass
class ScriptedUI:
    answers: list[Answer] = field(default_factory=list)
    events: list[tuple[Any, ...]] = field(default_factory=list)
    outcome: str | None = None

    def on_text(self, text: str) -> None:
        self.events.append(("text", text))

    def on_thinking(self, text: str) -> None:
        self.events.append(("thinking", text))

    def on_tool_call(self, call: ToolCall) -> None:
        self.events.append(("call", call.name))

    def approve(self, call: ToolCall, decision: Decision, preview: str | None) -> Answer:
        self.events.append(("approve", call.name, decision, preview))
        return self.answers.pop(0)

    def on_tool_result(self, call: ToolCall, result: ToolResult) -> None:
        self.events.append(("result", result))

    def on_stop(self, turn: Turn) -> None:
        self.events.append(("stop", turn.stop_reason))

    def on_step_limit(self, max_steps: int) -> None:
        self.events.append(("limit", max_steps))

    def on_usage(self, usage: Usage) -> None:
        self.events.append(("usage", usage))

    def on_interrupt(self) -> None:
        self.events.append(("interrupt",))


def echo(input: dict[str, Any]) -> str:
    return f"echo {input['word']}"


def crash(input: dict[str, Any]) -> str:
    raise RuntimeError("bug")


SCHEMA = {
    "type": "object",
    "properties": {"word": {"type": "string"}},
    "required": ["word"],
    "additionalProperties": False,
}
TOOLS = [Tool("echo", "Echo a word.", SCHEMA, echo), Tool("crash", "Always fails.", SCHEMA, crash)]


def call(id: str, name: str = "echo", **input: Any) -> ToolCall:
    return ToolCall(id, name, input or {"word": id})


def asks(*calls: ToolCall) -> Turn:
    return Turn(list(calls), "tool_use")


def says(text: str) -> Turn:
    return Turn([TextBlock(text)], "end_turn")


def interrupt(input: dict[str, Any]) -> str:
    raise KeyboardInterrupt


TOOLS.append(Tool("interrupt", "Gets Ctrl-C.", SCHEMA, interrupt))


def run(script: list[Turn | BaseException], fake_provider, max_steps: int = 50):
    provider = fake_provider(script)
    history = [user("go")]
    ui = ScriptedUI()
    ui.outcome = run_turn(history, provider, TOOLS, Approvals(Path.cwd()), ui, max_steps)
    return history, provider, ui


def test_a_reply_without_tool_calls_ends_the_turn(fake_provider) -> None:
    history, provider, ui = run([says("hi")], fake_provider)

    assert history == [user("go"), assistant([TextBlock("hi")])]
    assert ui.events == [("text", "hi"), ("usage", Usage())]
    assert ui.outcome == "done"


def test_tool_round_trip(fake_provider) -> None:
    ask = asks(call("t1"))
    history, provider, _ = run([ask, says("done")], fake_provider)

    assert history == [
        user("go"),
        assistant(ask.blocks),
        user([ToolResult("t1", "echo t1")]),
        assistant([TextBlock("done")]),
    ]
    # The second request carries the call and its result.
    assert provider.requests[1] == history[:3]


def test_several_calls_get_their_results_in_one_message_in_order(fake_provider) -> None:
    history, _, ui = run([asks(call("a"), call("b"), call("c")), says("done")], fake_provider)

    assert history[2] == user(
        [ToolResult("a", "echo a"), ToolResult("b", "echo b"), ToolResult("c", "echo c")]
    )
    assert [e for e in ui.events if e[0] == "call"] == [("call", "echo")] * 3


@pytest.mark.parametrize(
    ("bad_call", "message"),
    [
        (ToolCall("t1", "rm", {}), "Unknown tool 'rm'. Available: echo, crash, interrupt"),
        (
            ToolCall("t1", "echo", {"word": 3}),
            "Invalid input for echo: 'word' must be of type string",
        ),
        (ToolCall("t1", "echo", {}), "Invalid input for echo: missing required field 'word'"),
        (ToolCall("t1", "crash", {"word": "x"}), "crash failed: RuntimeError: bug"),
    ],
)
def test_tool_failures_go_back_to_the_model_as_errors(
    bad_call: ToolCall, message: str, fake_provider
) -> None:
    history, _, _ = run([asks(bad_call), says("sorry")], fake_provider)

    assert history[2] == user([ToolResult("t1", message, is_error=True)])
    assert history[3] == assistant([TextBlock("sorry")])


def test_real_tool_error_reaches_the_model(tmp_path: Path, fake_provider) -> None:
    provider = fake_provider([asks(ToolCall("t1", "read_file", {"path": "nope"})), says("ok")])
    history = [user("go")]

    run_turn(history, provider, make_tools(tmp_path), Approvals(tmp_path), ScriptedUI())

    assert history[2] == user([ToolResult("t1", "No such file: nope", is_error=True)])


def test_step_limit_stops_a_model_that_never_finishes(fake_provider) -> None:
    script: list[Turn | BaseException] = [asks(call(f"t{n}")) for n in range(3)]
    history, provider, ui = run(script, fake_provider, max_steps=3)

    assert len(provider.requests) == 3
    assert ui.events[-1] == ("limit", 3)
    assert ui.outcome == "step_limit"
    # Every call still got its result, so the history is valid to continue from.
    assert history[-1] == user([ToolResult("t2", "echo t2")])


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal", "pause_turn", None])
def test_an_incomplete_reply_is_discarded_and_its_tools_never_run(
    stop_reason: str | None, fake_provider
) -> None:
    cut_off = Turn([TextBlock("let me"), call("t1", "crash")], stop_reason)
    history, _, ui = run([cut_off], fake_provider)

    assert history == [user("go")]
    assert ui.events[-1] == ("stop", stop_reason)
    assert ui.outcome == "stopped"
    assert not any(event[0] == "call" for event in ui.events)


def test_an_incomplete_reply_after_a_tool_step_keeps_the_earlier_steps(fake_provider) -> None:
    ask = asks(call("t1"))
    history, _, _ = run([ask, Turn([TextBlock("no")], "refusal")], fake_provider)

    assert history == [user("go"), assistant(ask.blocks), user([ToolResult("t1", "echo t1")])]


@pytest.mark.parametrize("stop_reason", ["end_turn", "tool_use", "stop_sequence"])
def test_complete_stop_reasons_are_accepted(stop_reason: str, fake_provider) -> None:
    history, _, _ = run([Turn([TextBlock("hi")], stop_reason)], fake_provider)

    assert history[-1] == assistant([TextBlock("hi")])


def test_usage_of_every_request_is_reported_even_when_discarded(fake_provider) -> None:
    first, second = Usage(10, 1), Usage(20, 2, cache_read_tokens=5)
    script: list[Turn | BaseException] = [
        Turn([call("t1")], "tool_use", first),
        Turn([TextBlock("no")], "refusal", second),
    ]
    _, _, ui = run(script, fake_provider)

    assert [event[1] for event in ui.events if event[0] == "usage"] == [first, second]


def test_ctrl_c_while_streaming_drops_the_partial_reply(fake_provider) -> None:
    history, _, ui = run([KeyboardInterrupt()], fake_provider)

    assert history == [user("go")]
    assert ui.events == [("interrupt",)]
    assert ui.outcome == "interrupted"


def test_ctrl_c_during_tools_still_gives_every_call_a_result(fake_provider) -> None:
    ask = asks(call("a"), call("b", "interrupt"), call("c"))
    history, provider, ui = run([ask], fake_provider)

    assert history == [
        user("go"),
        assistant(ask.blocks),
        user(
            [
                ToolResult("a", "echo a"),
                ToolResult("b", INTERRUPTED_RUNNING, is_error=True),
                ToolResult("c", INTERRUPTED_PENDING, is_error=True),
            ]
        ),
    ]
    assert len(provider.requests) == 1
    assert ui.events[-1] == ("interrupt",)
    assert ui.outcome == "interrupted"


def test_provider_errors_reach_the_caller(fake_provider) -> None:
    with pytest.raises(ProviderError):
        run([ProviderError("Rate limited.")], fake_provider)


def run_tools(
    root: Path, calls: list[ToolCall], answers: list[Answer], fake_provider
) -> tuple[list[Message], ScriptedUI]:
    provider = fake_provider([asks(*calls), says("ok")])
    history = [user("go")]
    ui = ScriptedUI(answers)
    run_turn(history, provider, make_tools(root), Approvals(root), ui)
    return history, ui


def write_call(id: str, path: str = "a.txt", content: str = "new\n") -> ToolCall:
    return ToolCall(id, "write_file", {"path": path, "content": content})


def approvals_asked(ui: ScriptedUI) -> list[tuple[Any, ...]]:
    return [event for event in ui.events if event[0] == "approve"]


def test_an_approved_write_runs_after_showing_its_diff(tmp_path: Path, fake_provider) -> None:
    (tmp_path / "a.txt").write_text("old\n")

    history, ui = run_tools(tmp_path, [write_call("t1")], ["yes"], fake_provider)

    assert history[2] == user([ToolResult("t1", "Overwrote a.txt (1 lines).")])
    [(_, name, decision, preview)] = approvals_asked(ui)
    assert (name, decision.reason) == ("write_file", "write_file changes files")
    assert preview.splitlines()[-2:] == ["-old", "+new"]


def test_a_denied_write_reaches_the_model_as_an_error(tmp_path: Path, fake_provider) -> None:
    history, _ = run_tools(tmp_path, [write_call("t1")], ["no"], fake_provider)

    denied = ToolResult("t1", "The developer denied this write_file call.", is_error=True)
    assert history[2] == user([denied])
    assert history[3] == assistant([TextBlock("ok")])
    assert not (tmp_path / "a.txt").exists()


def test_a_denial_does_not_stop_later_calls(tmp_path: Path, fake_provider) -> None:
    calls = [write_call("t1", "a.txt"), write_call("t2", "b.txt")]

    history, _ = run_tools(tmp_path, calls, ["no", "yes"], fake_provider)

    assert [r.is_error for r in history[2].content if isinstance(r, ToolResult)] == [True, False]
    assert (tmp_path / "b.txt").exists()


def test_always_stops_asking_for_that_tool(tmp_path: Path, fake_provider) -> None:
    calls = [write_call("t1", "a.txt"), write_call("t2", "b.txt")]

    _, ui = run_tools(tmp_path, calls, ["always"], fake_provider)

    assert len(approvals_asked(ui)) == 1
    assert (tmp_path / "b.txt").exists()


def test_always_is_ignored_where_it_is_not_offered(tmp_path: Path, fake_provider) -> None:
    calls = [write_call("t1", ".env"), write_call("t2", "b.txt")]

    _, ui = run_tools(tmp_path, calls, ["always", "yes"], fake_provider)

    assert len(approvals_asked(ui)) == 2


def test_reading_a_secret_asks_first(tmp_path: Path, fake_provider) -> None:
    (tmp_path / ".env").write_text("SECRET=1")
    read_env = ToolCall("t1", "read_file", {"path": ".env"})

    history, ui = run_tools(tmp_path, [read_env], ["yes"], fake_provider)

    assert history[2] == user([ToolResult("t1", "     1\tSECRET=1")])
    [(_, _, decision, preview)] = approvals_asked(ui)
    assert decision == Decision("ask", ".env may contain secrets")
    assert preview is None


def test_an_edit_that_cannot_apply_fails_without_asking(tmp_path: Path, fake_provider) -> None:
    (tmp_path / "a.py").write_text("x = 1\n")
    bad_edit = ToolCall("t1", "edit_file", {"path": "a.py", "old_str": "y", "new_str": "z"})

    history, ui = run_tools(tmp_path, [bad_edit], [], fake_provider)

    [result] = history[2].content
    assert isinstance(result, ToolResult) and result.is_error
    assert "old_str was not found" in result.content
    assert approvals_asked(ui) == []


def test_a_write_outside_is_denied_without_asking(tmp_path: Path, fake_provider) -> None:
    history, ui = run_tools(tmp_path, [write_call("t1", "../x")], [], fake_provider)

    denied = ToolResult("t1", "../x is outside the working directory.", is_error=True)
    assert history[2] == user([denied])
    assert approvals_asked(ui) == []


def bash_call(id: str, command: str) -> ToolCall:
    return ToolCall(id, "bash", {"command": command})


def test_an_approved_command_runs_and_its_output_reaches_the_model(
    tmp_path: Path, fake_provider
) -> None:
    history, ui = run_tools(tmp_path, [bash_call("t1", "echo hi; exit 1")], ["yes"], fake_provider)

    assert history[2] == user([ToolResult("t1", "hi\n[exit code 1]")])
    [(_, _, decision, preview)] = approvals_asked(ui)
    assert decision.always_for == "this exact command"
    assert preview == "$ echo hi; exit 1"


def test_always_for_a_command_still_asks_for_other_commands(tmp_path: Path, fake_provider) -> None:
    calls = [bash_call("t1", "true"), bash_call("t2", "true"), bash_call("t3", "touch x")]

    _, ui = run_tools(tmp_path, calls, ["always", "no"], fake_provider)

    assert [event[3] for event in approvals_asked(ui)] == ["$ true", "$ touch x"]
    assert not (tmp_path / "x").exists()


@pytest.mark.live
def test_live_model_runs_a_command(tmp_path: Path) -> None:
    tools = make_tools(tmp_path)
    provider = AnthropicProvider("claude-sonnet-5-5", "low", "Use your tools.", tools)
    history: list[Message] = [
        user("Use bash to run `echo $((6 * 7))` and tell me the number it printed.")
    ]
    ui = ScriptedUI(answers=["yes"] * 5)

    run_turn(history, provider, tools, Approvals(tmp_path), ui)

    assert any(event[0] == "approve" and event[1] == "bash" for event in ui.events)
    final = history[-1].content
    assert any(isinstance(b, TextBlock) and "42" in b.text for b in final)


@pytest.mark.live
def test_live_multi_step_run_replays_thinking(tmp_path: Path) -> None:
    # Easy tasks get no thinking at all, so each step needs real reasoning.
    (tmp_path / "start.txt").write_text(
        "Find the smallest prime number greater than 4000 whose digits sum to 13. "
        "Read the file named after it with .txt appended.\n"
    )
    (tmp_path / "4027.txt").write_text(
        "Count the integers from 1 to 200 that are divisible by 3 or 7 but not both, "
        "then read the file named after that count with .txt appended.\n"
    )
    (tmp_path / "76.txt").write_text("The secret word is lantern.\n")
    tools = make_tools(tmp_path)
    provider = AnthropicProvider("claude-sonnet-5-5", "max", "Use your tools.", tools)
    history: list[Message] = [
        user("Follow the instructions in start.txt one file at a time. What is the secret word?")
    ]
    ui = ScriptedUI()

    run_turn(history, provider, tools, Approvals(tmp_path), ui)

    stops = [event for event in ui.events if event[0] in ("stop", "limit")]
    assert stops == []
    replies = [m for m in history if m.role == "assistant"]
    assert len(replies) >= 3
    final = replies[-1].content
    assert any(isinstance(b, TextBlock) and "lantern" in b.text.lower() for b in final)
    # Thinking from earlier steps was sent back on later requests without being rejected.
    assert any(isinstance(b, OpaqueBlock) for m in replies[:-1] for b in m.content)


def _pytest_passes(root: Path) -> bool:
    run = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=root, capture_output=True)
    return run.returncode == 0


@pytest.mark.live
def test_live_agent_fixes_the_example(tmp_path: Path) -> None:
    # The definition of done: read, edit, run pytest, see it pass, report back.
    root = tmp_path / "buggy_calc"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    assert not _pytest_passes(root)
    tools = make_tools(root)
    provider = AnthropicProvider("claude-sonnet-5-5", "low", system_prompt(root), tools)
    history: list[Message] = [user("The test suite fails. Find out why and fix it.")]
    ui = ScriptedUI(answers=["yes"] * 20)

    outcome = run_turn(history, provider, tools, Approvals(root), ui)

    assert outcome == "done"
    asked = [event[1] for event in ui.events if event[0] == "approve"]
    assert "edit_file" in asked
    assert "bash" in asked
    assert _pytest_passes(root)
    # Fixed in the code, not by changing what the tests expect.
    assert (root / "test_calc.py").read_text() == (EXAMPLE / "test_calc.py").read_text()
