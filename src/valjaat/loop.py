from collections.abc import Callable
from typing import Protocol

from valjaat.messages import Message, Turn

TextCallback = Callable[[str], None]


class Provider(Protocol):
    def complete(
        self,
        history: list[Message],
        on_text: TextCallback,
        on_thinking: TextCallback,
    ) -> Turn: ...
