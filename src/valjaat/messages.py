from dataclasses import dataclass, field
from typing import Any, Literal

# Stop reasons that mean the model finished what it was saying. Anything else, including a
# reason added after this was written, is treated as unsafe to act on.
_COMPLETE_STOP_REASONS = {"end_turn", "tool_use", "stop_sequence"}


class ProviderError(Exception):
    """A request failed. The message is written for the person at the terminal."""


@dataclass(frozen=True)
class TextBlock:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class OpaqueBlock:
    """A provider-specific block, such as signed thinking, that must be resent unchanged."""

    data: dict[str, Any]


Block = TextBlock | ToolCall | ToolResult | OpaqueBlock


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant"]
    content: list[Block]


def user(content: str | list[Block]) -> Message:
    return Message("user", [TextBlock(content)] if isinstance(content, str) else content)


def assistant(blocks: list[Block]) -> Message:
    return Message("assistant", blocks)


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class Turn:
    """One complete reply from the model."""

    blocks: list[Block]
    stop_reason: str | None
    usage: Usage = field(default_factory=Usage)
    # Why a refusal happened, when the provider says.
    stop_detail: str | None = None

    @property
    def incomplete(self) -> bool:
        return self.stop_reason not in _COMPLETE_STOP_REASONS

    @property
    def tool_calls(self) -> list[ToolCall]:
        return [block for block in self.blocks if isinstance(block, ToolCall)]
