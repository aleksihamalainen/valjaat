import pytest

from valjaat.messages import TextBlock, ToolCall, Turn, user


@pytest.mark.parametrize(
    ("stop_reason", "incomplete"),
    [
        ("end_turn", False),
        ("tool_use", False),
        ("stop_sequence", False),
        ("max_tokens", True),
        ("refusal", True),
        ("a_reason_added_later", True),
        (None, True),
    ],
)
def test_incomplete_unless_stop_reason_is_known_good(
    stop_reason: str | None, incomplete: bool
) -> None:
    assert Turn([], stop_reason).incomplete is incomplete


def test_tool_calls_filters_blocks() -> None:
    call = ToolCall("id", "read_file", {"path": "a.py"})

    assert Turn([TextBlock("hi"), call], "tool_use").tool_calls == [call]


def test_user_wraps_a_string_in_a_text_block() -> None:
    assert user("hi").content == [TextBlock("hi")]
