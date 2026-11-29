import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

from valjaat.loop import Provider, TextCallback
from valjaat.messages import (
    Block,
    Message,
    OpaqueBlock,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
    Turn,
)

_BLOCK_TYPES: dict[type, str] = {
    TextBlock: "text",
    ToolCall: "tool_call",
    ToolResult: "tool_result",
    OpaqueBlock: "opaque",
}


def default_path() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    name = f"{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}.jsonl"
    return Path(state) / "valjaat" / "transcripts" / name


def block_to_json(block: Block) -> dict[str, Any]:
    return {"type": _BLOCK_TYPES[type(block)], **asdict(block)}


class Transcript:
    """An append-only JSONL log of one session.

    It wraps the provider, so it records each request as the model received it: every message
    in order, then each reply's stop reason and token usage. Replies that were refused or cut
    off never enter the history, so they are recorded here as "discarded".
    """

    def __init__(self, path: Path, provider: Provider, setup: dict[str, Any]) -> None:
        self.path = path
        self._provider = provider
        self._written = 0
        path.parent.mkdir(parents=True, exist_ok=True)
        # It holds everything the agent read, which may include secrets.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self._file = open(fd, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
        self._write({"type": "session", **setup})

    def _write(self, record: dict[str, Any]) -> None:
        self._file.write(json.dumps(record, ensure_ascii=False) + "\n")

    def sync(self, history: list[Message]) -> None:
        """Write the messages added since the last call. History only grows, so that's all."""
        for message in history[self._written :]:
            content = [block_to_json(block) for block in message.content]
            self._write({"type": "message", "role": message.role, "content": content})
        self._written = len(history)

    def complete(
        self,
        history: list[Message],
        on_text: TextCallback,
        on_thinking: TextCallback,
    ) -> Turn:
        self.sync(history)
        try:
            turn = self._provider.complete(history, on_text, on_thinking)
        except ProviderError as error:
            self._write({"type": "error", "message": str(error)})
            raise
        except KeyboardInterrupt:
            self._write({"type": "interrupted"})
            raise
        record: dict[str, Any] = {
            "type": "reply",
            "stop_reason": turn.stop_reason,
            "usage": asdict(turn.usage),
        }
        if turn.stop_detail:
            record["stop_detail"] = turn.stop_detail
        if turn.incomplete:
            record["discarded"] = [block_to_json(block) for block in turn.blocks]
        self._write(record)
        return turn

    def close(self) -> None:
        self._file.close()
