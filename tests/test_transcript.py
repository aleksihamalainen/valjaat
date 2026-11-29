import json
import stat
from pathlib import Path
from typing import Any

import pytest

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
from valjaat.transcript import Transcript, block_to_json, default_path


def ignore(_: str) -> None:
    pass


def records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        (TextBlock("hi"), {"type": "text", "text": "hi"}),
        (
            ToolCall("t1", "bash", {"command": "ls"}),
            {"type": "tool_call", "id": "t1", "name": "bash", "input": {"command": "ls"}},
        ),
        (
            ToolResult("t1", "out", True),
            {"type": "tool_result", "tool_call_id": "t1", "content": "out", "is_error": True},
        ),
        (
            OpaqueBlock({"type": "thinking", "x": 1}),
            {"type": "opaque", "data": {"type": "thinking", "x": 1}},
        ),
    ],
)
def test_blocks_are_written_with_their_type(block, expected: dict[str, Any]) -> None:
    assert block_to_json(block) == expected


def test_each_message_is_written_once_in_order(fake_provider, tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    reply = Turn([TextBlock("hi")], "end_turn", Usage(10, 2, 3, 4))
    transcript = Transcript(path, fake_provider([reply, reply]), {"model": "m"})
    history = [user("one")]

    transcript.complete(history, ignore, ignore)
    history.append(assistant(reply.blocks))
    history.append(user("two"))
    transcript.complete(history, ignore, ignore)
    transcript.sync(history)
    transcript.close()

    written = records(path)
    assert written[0] == {"type": "session", "model": "m"}
    assert [(r["type"], r.get("role")) for r in written[1:]] == [
        ("message", "user"),
        ("reply", None),
        ("message", "assistant"),
        ("message", "user"),
        ("reply", None),
    ]
    assert written[2] == {
        "type": "reply",
        "stop_reason": "end_turn",
        "usage": {
            "input_tokens": 10,
            "output_tokens": 2,
            "cache_read_tokens": 3,
            "cache_write_tokens": 4,
        },
    }


def test_a_discarded_reply_is_kept_in_the_transcript(fake_provider, tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    refused = Turn([TextBlock("part")], "refusal", stop_detail="cyber")
    transcript = Transcript(path, fake_provider([refused]), {})

    transcript.complete([user("go")], ignore, ignore)
    transcript.close()

    last = records(path)[-1]
    assert last["stop_detail"] == "cyber"
    assert last["discarded"] == [{"type": "text", "text": "part"}]


@pytest.mark.parametrize(
    ("failure", "record"),
    [
        (ProviderError("Rate limited."), {"type": "error", "message": "Rate limited."}),
        (KeyboardInterrupt(), {"type": "interrupted"}),
    ],
)
def test_failed_requests_are_recorded_and_still_raise(
    failure: BaseException, record: dict[str, Any], fake_provider, tmp_path: Path
) -> None:
    path = tmp_path / "t.jsonl"
    transcript = Transcript(path, fake_provider([failure]), {})

    with pytest.raises(type(failure)):
        transcript.complete([user("go")], ignore, ignore)
    transcript.close()

    assert records(path)[-1] == record


def test_only_the_owner_can_read_it(fake_provider, tmp_path: Path) -> None:
    path = tmp_path / "deep" / "t.jsonl"
    Transcript(path, fake_provider([]), {}).close()

    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_default_path_is_in_the_state_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    path = default_path()

    assert path.parent == tmp_path / "valjaat" / "transcripts"
    assert path.suffix == ".jsonl"
