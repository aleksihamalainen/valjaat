import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anthropic
import httpx2
import pytest
from anthropic.types import RedactedThinkingBlock, RefusalStopDetails, ThinkingBlock
from anthropic.types import TextBlock as ApiTextBlock
from anthropic.types import ToolUseBlock as ApiToolUseBlock

from valjaat.messages import (
    Block,
    OpaqueBlock,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
    assistant,
    user,
)
from valjaat.providers.anthropic import (
    AnthropicProvider,
    block_from_api,
    block_to_api,
    message_to_api,
    stop_detail_from_api,
)
from valjaat.tools import make_tools

Handler = Callable[[httpx2.Request], httpx2.Response]


def sse(*events: dict[str, Any]) -> httpx2.Response:
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)


def reply_events(stop_reason: str = "end_turn") -> list[dict[str, Any]]:
    """A streamed reply: a signed thinking block, then text split over two deltas."""
    return [
        {
            "type": "message_start",
            "message": {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "test-model",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 10,
                    "output_tokens": 1,
                    "cache_read_input_tokens": 7,
                    "cache_creation_input_tokens": 3,
                },
            },
        },
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "thinking_delta", "thinking": "hmm"},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "signature_delta", "signature": "sig"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "text_delta", "text": "Hel"},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "text_delta", "text": "lo"},
        },
        {"type": "content_block_stop", "index": 1},
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 20},
        },
        {"type": "message_stop"},
    ]


def provider_with(handler: Handler) -> AnthropicProvider:
    """The real SDK and stream parser, with only the network replaced."""
    client = anthropic.Anthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    return AnthropicProvider("test-model", "medium", "Be brief.", [], client)


def ignore(_: str) -> None:
    pass


def test_text_converts_both_ways() -> None:
    block = block_from_api(ApiTextBlock(type="text", text="hi"))

    assert block == TextBlock("hi")
    assert block_to_api(block) == {"type": "text", "text": "hi"}


def test_tool_call_converts_both_ways() -> None:
    api_block = ApiToolUseBlock(type="tool_use", id="t1", name="ls", input={"path": "."})

    block = block_from_api(api_block)

    assert block == ToolCall("t1", "ls", {"path": "."})
    assert block_to_api(block) == {
        "type": "tool_use",
        "id": "t1",
        "name": "ls",
        "input": {"path": "."},
    }


def test_tool_result_converts_to_api() -> None:
    assert block_to_api(ToolResult("t1", "nope", is_error=True)) == {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": "nope",
        "is_error": True,
    }


@pytest.mark.parametrize(
    ("api_block", "expected"),
    [
        (
            ThinkingBlock(type="thinking", thinking="why", signature="sig=="),
            {"type": "thinking", "thinking": "why", "signature": "sig=="},
        ),
        (
            RedactedThinkingBlock(type="redacted_thinking", data="enc"),
            {"type": "redacted_thinking", "data": "enc"},
        ),
    ],
)
def test_opaque_blocks_round_trip_unchanged(
    api_block: ThinkingBlock | RedactedThinkingBlock, expected: dict[str, Any]
) -> None:
    block = block_from_api(api_block)

    assert isinstance(block, OpaqueBlock)
    assert block_to_api(block) == expected


def test_message_to_api_keeps_role_and_block_order() -> None:
    blocks: list[Block] = [OpaqueBlock({"type": "thinking"}), TextBlock("hi")]

    assert message_to_api(assistant(blocks)) == {
        "role": "assistant",
        "content": [{"type": "thinking"}, {"type": "text", "text": "hi"}],
    }


def test_complete_sends_the_agreed_request_settings() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        assert "anthropic-beta" not in request.headers
        return sse(*reply_events())

    provider_with(handler).complete([user("hi")], ignore, ignore)

    body = bodies[0]
    assert body["model"] == "test-model"
    assert body["max_tokens"] == 64000
    assert body["system"] == "Be brief."
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert body["output_config"] == {"effort": "medium"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


def test_complete_streams_deltas_and_returns_the_final_turn() -> None:
    text: list[str] = []
    thinking: list[str] = []
    provider = provider_with(lambda _: sse(*reply_events()))

    turn = provider.complete([user("hi")], text.append, thinking.append)

    assert text == ["Hel", "lo"]
    assert thinking == ["hmm"]
    assert turn.blocks == [
        OpaqueBlock({"type": "thinking", "thinking": "hmm", "signature": "sig"}),
        TextBlock("Hello"),
    ]
    assert turn.stop_reason == "end_turn"
    assert not turn.incomplete
    assert turn.usage.cache_read_tokens == 7
    assert turn.usage.cache_write_tokens == 3
    assert turn.usage.output_tokens == 20


def test_streamed_thinking_block_replays_exactly() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return sse(*reply_events())

    provider = provider_with(handler)
    turn = provider.complete([user("hi")], ignore, ignore)
    provider.complete([user("hi"), assistant(turn.blocks), user("more")], ignore, ignore)

    assert bodies[1]["messages"][1]["content"][0] == {
        "type": "thinking",
        "thinking": "hmm",
        "signature": "sig",
    }


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_stopped_reply_is_marked_incomplete(stop_reason: str) -> None:
    provider = provider_with(lambda _: sse(*reply_events(stop_reason)))

    assert provider.complete([user("hi")], ignore, ignore).incomplete


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "Authentication failed"),
        (403, "Permission denied"),
        (404, "Model not found: test-model"),
        (429, "Rate limited"),
        (400, "API error 400"),
        (500, "API error 500"),
    ],
)
def test_http_errors_become_provider_errors(status: int, expected: str) -> None:
    error = {"type": "error", "error": {"type": "api_error", "message": "boom"}}
    provider = provider_with(lambda _: httpx2.Response(status, json=error))

    with pytest.raises(ProviderError, match=expected):
        provider.complete([user("hi")], ignore, ignore)


def test_connection_failure_becomes_a_provider_error() -> None:
    def handler(_: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no route")

    with pytest.raises(ProviderError, match="Could not reach the API"):
        provider_with(handler).complete([user("hi")], ignore, ignore)


def test_error_event_mid_stream_becomes_a_provider_error() -> None:
    failure = {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}
    provider = provider_with(lambda _: sse(*reply_events()[:7], failure))

    with pytest.raises(ProviderError, match="busy"):
        provider.complete([user("hi")], ignore, ignore)


def test_missing_credentials_become_a_provider_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    client = anthropic.Anthropic(
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(
            transport=httpx2.MockTransport(lambda _: sse(*reply_events()))
        ),
    )
    provider = AnthropicProvider("test-model", "medium", "Be brief.", [], client)

    with pytest.raises(ProviderError, match="No API credentials"):
        provider.complete([user("hi")], ignore, ignore)


LIVE_MODEL = "claude-sonnet-5-5"


@pytest.mark.live
def test_live_two_turn_chat_remembers_context() -> None:
    provider = AnthropicProvider(LIVE_MODEL, "low", "Be brief.", [])
    history = [user("My favourite number is 7321. Reply with just OK.")]

    first = provider.complete(history, ignore, ignore)
    history += [assistant(first.blocks), user("What is my favourite number?")]
    second = provider.complete(history, ignore, ignore)

    assert not second.incomplete
    assert any(isinstance(b, TextBlock) and "7321" in b.text for b in second.blocks)


@pytest.mark.live
def test_live_second_request_reads_the_prompt_cache() -> None:
    long_system = "You are a careful assistant.\n" + "Prefer short, exact answers.\n" * 300
    provider = AnthropicProvider(LIVE_MODEL, "low", long_system, [])
    history = [user("Reply with just OK.")]

    first = provider.complete(history, ignore, ignore)
    history += [assistant(first.blocks), user("Reply with just OK again.")]
    second = provider.complete(history, ignore, ignore)

    assert first.usage.cache_write_tokens + first.usage.cache_read_tokens > 0
    assert second.usage.cache_read_tokens > 0


@pytest.mark.live
def test_live_two_user_messages_in_a_row_are_accepted() -> None:
    provider = AnthropicProvider(LIVE_MODEL, "low", "Be brief.", [])

    turn = provider.complete([user("Hello."), user("Reply with just OK.")], ignore, ignore)

    assert not turn.incomplete


def tool_use_events(*json_parts: str) -> list[dict[str, Any]]:
    """A streamed reply that is a single tool call, its input sent in pieces."""
    start, *_, delta, stop = reply_events("tool_use")
    deltas = [
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "input_json_delta", "partial_json": part},
        }
        for part in json_parts
    ]
    return [
        start,
        {
            "type": "content_block_start",
            "index": 0,
            "content_block": {"type": "tool_use", "id": "t1", "name": "read_file", "input": {}},
        },
        *deltas,
        {"type": "content_block_stop", "index": 0},
        delta,
        stop,
    ]


def test_tools_are_sent_with_eager_input_streaming(tmp_path: Path) -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return sse(*reply_events())

    client = anthropic.Anthropic(
        api_key="test",
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    tools = make_tools(tmp_path)
    AnthropicProvider("test-model", "medium", "Be brief.", tools, client).complete(
        [user("hi")], ignore, ignore
    )

    sent = bodies[0]["tools"]
    assert [t["name"] for t in sent] == ["read_file", "list_dir", "write_file", "edit_file", "bash"]
    assert sent[0] == {
        "name": "read_file",
        "description": tools[0].description,
        "input_schema": tools[0].input_schema,
        "eager_input_streaming": True,
    }


def test_streamed_tool_input_is_assembled_into_a_tool_call() -> None:
    provider = provider_with(lambda _: sse(*tool_use_events('{"path": "a', '.py"}')))

    turn = provider.complete([user("hi")], ignore, ignore)

    assert turn.tool_calls == [ToolCall("t1", "read_file", {"path": "a.py"})]
    assert not turn.incomplete


def test_unparseable_tool_input_becomes_a_provider_error() -> None:
    provider = provider_with(lambda _: sse(*tool_use_events('{"path": nope}')))

    with pytest.raises(ProviderError, match="not valid JSON"):
        provider.complete([user("hi")], ignore, ignore)


def test_refusal_details_reach_the_turn() -> None:
    events = reply_events("refusal")
    events[-2]["delta"]["stop_details"] = {
        "type": "refusal",
        "category": "cyber",
        "explanation": "Looks like malware.",
    }
    provider = provider_with(lambda _: sse(*events))

    turn = provider.complete([user("hi")], ignore, ignore)

    assert turn.stop_detail == "cyber: Looks like malware."


@pytest.mark.parametrize(
    ("details", "expected"),
    [
        (None, None),
        (RefusalStopDetails(type="refusal"), None),
        (RefusalStopDetails(type="refusal", category="bio"), "bio"),
    ],
)
def test_refusal_details_may_be_missing(
    details: RefusalStopDetails | None, expected: str | None
) -> None:
    assert stop_detail_from_api(details) == expected
