from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from valjaat.approvals import Approvals, Decision
from valjaat.messages import Block, Message, ToolCall, ToolResult, Turn, assistant, user
from valjaat.tools import Tool, ToolError, validate

TextCallback = Callable[[str], None]
Answer = Literal["yes", "no", "always"]


class Provider(Protocol):
    def complete(
        self,
        history: list[Message],
        on_text: TextCallback,
        on_thinking: TextCallback,
    ) -> Turn: ...


class AgentUI(Protocol):
    def on_text(self, text: str) -> None: ...

    def on_thinking(self, text: str) -> None: ...

    def on_tool_call(self, call: ToolCall) -> None: ...

    def approve(self, call: ToolCall, decision: Decision, preview: str | None) -> Answer:
        """Ask the developer whether the call may run. Only offer "always" if decision allows."""
        ...

    def on_tool_result(self, call: ToolCall, result: ToolResult) -> None: ...

    def on_stop(self, turn: Turn) -> None:
        """The reply was refused or cut off, and has been discarded."""
        ...

    def on_step_limit(self, max_steps: int) -> None: ...


def run_turn(
    history: list[Message],
    provider: Provider,
    tools: Sequence[Tool],
    approvals: Approvals,
    ui: AgentUI,
    max_steps: int = 50,
) -> None:
    """Run one user turn: call the model, run its tools, repeat until it stops asking.

    ProviderError is left to the caller. Everything a tool does becomes a ToolResult.
    """
    by_name = {tool.name: tool for tool in tools}
    for _ in range(max_steps):
        turn = provider.complete(history, ui.on_text, ui.on_thinking)
        if turn.incomplete:
            # A reply cut off mid tool call may have a truncated input, so none of it runs.
            ui.on_stop(turn)
            return
        history.append(assistant(turn.blocks))
        if not turn.tool_calls:
            return

        results: list[Block] = []
        for call in turn.tool_calls:
            ui.on_tool_call(call)
            result = execute(call, by_name, approvals, ui)
            ui.on_tool_result(call, result)
            results.append(result)
        # Every call needs its result, and all of them go back in one message.
        history.append(user(results))
    ui.on_step_limit(max_steps)


def execute(
    call: ToolCall, tools: dict[str, Tool], approvals: Approvals, ui: AgentUI
) -> ToolResult:
    tool = tools.get(call.name)
    if tool is None:
        available = ", ".join(tools)
        return ToolResult(call.id, f"Unknown tool '{call.name}'. Available: {available}", True)
    problem = validate(tool.input_schema, call.input)
    if problem:
        return ToolResult(call.id, f"Invalid input for {call.name}: {problem}", True)
    try:
        decision = approvals.decide(tool, call.input)
        if decision.verdict == "deny":
            return ToolResult(call.id, decision.reason, True)
        if decision.verdict == "ask":
            # An edit that would fail anyway fails here, before the developer is asked.
            preview = tool.preview(call.input) if tool.preview else None
            answer = ui.approve(call, decision, preview)
            if answer == "no":
                return ToolResult(call.id, f"The developer denied this {call.name} call.", True)
            if answer == "always" and decision.always_for is not None:
                approvals.grant(tool, call.input)
        return ToolResult(call.id, tool.run(call.input))
    except ToolError as error:
        return ToolResult(call.id, str(error), True)
    except Exception as error:
        # A bug in a tool must not end the session. The model sees it and can work around it.
        return ToolResult(call.id, f"{call.name} failed: {type(error).__name__}: {error}", True)
