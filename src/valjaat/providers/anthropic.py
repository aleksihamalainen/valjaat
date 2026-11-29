from collections.abc import Sequence
from typing import Any, Literal, cast

import anthropic
from anthropic.types import ContentBlock, MessageParam, RefusalStopDetails, ToolParam
from anthropic.types import Usage as ApiUsage

from valjaat.loop import TextCallback
from valjaat.messages import (
    Block,
    Message,
    OpaqueBlock,
    ProviderError,
    TextBlock,
    ToolCall,
    ToolResult,
    Turn,
    Usage,
)
from valjaat.tools import Tool

Effort = Literal["low", "medium", "high", "xhigh", "max"]

MAX_TOKENS = 64000


def block_from_api(block: ContentBlock) -> Block:
    if block.type == "text":
        return TextBlock(block.text)
    if block.type == "tool_use":
        return ToolCall(block.id, block.name, block.input)
    # Thinking blocks are signed, so anything we don't model is kept exactly as it arrived.
    return OpaqueBlock(block.model_dump(mode="json", exclude_none=True))


def block_to_api(block: Block) -> dict[str, Any]:
    match block:
        case TextBlock(text):
            return {"type": "text", "text": text}
        case ToolCall(id, name, input):
            return {"type": "tool_use", "id": id, "name": name, "input": input}
        case ToolResult(tool_call_id, content, is_error):
            return {
                "type": "tool_result",
                "tool_use_id": tool_call_id,
                "content": content,
                "is_error": is_error,
            }
        case OpaqueBlock(data):
            return data


def tool_to_api(tool: Tool) -> ToolParam:
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": tool.input_schema,
        # Streams large inputs as they are written. The API stops validating them, so
        # loop.execute() validates every input before running the tool.
        "eager_input_streaming": True,
    }


def message_to_api(message: Message) -> MessageParam:
    content = [block_to_api(block) for block in message.content]
    return cast(MessageParam, {"role": message.role, "content": content})


def usage_from_api(usage: ApiUsage) -> Usage:
    return Usage(
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
    )


def stop_detail_from_api(details: RefusalStopDetails | None) -> str | None:
    # Informational only: either field, or the whole object, can be missing on a refusal.
    if details is None:
        return None
    parts = [part for part in (details.category, details.explanation) if part]
    return ": ".join(parts) or None


class AnthropicProvider:
    def __init__(
        self,
        model: str,
        effort: Effort,
        system: str,
        tools: Sequence[Tool],
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self._model = model
        self._effort: Effort = effort
        self._system = system
        self._tools = [tool_to_api(tool) for tool in tools]
        self._client = client or anthropic.Anthropic()

    def complete(
        self,
        history: list[Message],
        on_text: TextCallback,
        on_thinking: TextCallback,
    ) -> Turn:
        try:
            with self._client.messages.stream(
                model=self._model,
                max_tokens=MAX_TOKENS,
                system=self._system,
                messages=[message_to_api(message) for message in history],
                tools=self._tools,
                thinking={"type": "adaptive", "display": "summarized"},
                output_config={"effort": self._effort},
                cache_control={"type": "ephemeral"},
            ) as stream:
                for event in stream:
                    if event.type == "text":
                        on_text(event.text)
                    elif event.type == "thinking":
                        on_thinking(event.thinking)
                reply = stream.get_final_message()
        except anthropic.AuthenticationError as error:
            raise ProviderError("Authentication failed. Check ANTHROPIC_API_KEY.") from error
        except anthropic.PermissionDeniedError as error:
            raise ProviderError(f"Permission denied: {error.message}") from error
        except anthropic.NotFoundError as error:
            raise ProviderError(f"Model not found: {self._model}") from error
        except anthropic.RateLimitError as error:
            raise ProviderError("Rate limited. Wait a moment and try again.") from error
        except anthropic.APIStatusError as error:
            raise ProviderError(f"API error {error.status_code}: {error.message}") from error
        except anthropic.APIConnectionError as error:
            raise ProviderError(f"Could not reach the API: {error}") from error
        except anthropic.AnthropicError as error:
            raise ProviderError(f"Request failed: {error}") from error
        except ValueError as error:
            # With eager input streaming the SDK raises this for tool input it cannot parse.
            raise ProviderError(
                f"The model sent tool input that is not valid JSON: {error}"
            ) from error
        except TypeError as error:
            # The SDK reports missing credentials as a TypeError, with no class of its own.
            if "authentication method" not in str(error):
                raise
            raise ProviderError("No API credentials found. Set ANTHROPIC_API_KEY.") from error

        return Turn(
            blocks=[block_from_api(block) for block in reply.content],
            stop_reason=reply.stop_reason,
            usage=usage_from_api(reply.usage),
            stop_detail=stop_detail_from_api(reply.stop_details),
        )
