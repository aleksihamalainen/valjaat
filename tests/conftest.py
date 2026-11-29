from dataclasses import dataclass, field

import pytest

from valjaat.loop import TextCallback
from valjaat.messages import Message, OpaqueBlock, TextBlock, Turn


@dataclass
class FakeProvider:
    """Replays scripted turns. An exception in the script is raised instead of returned."""

    script: list[Turn | BaseException]
    requests: list[list[Message]] = field(default_factory=list)

    def complete(
        self,
        history: list[Message],
        on_text: TextCallback,
        on_thinking: TextCallback,
    ) -> Turn:
        self.requests.append(list(history))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        for block in step.blocks:
            if isinstance(block, TextBlock):
                on_text(block.text)
            elif isinstance(block, OpaqueBlock):
                on_thinking(block.data["thinking"])
        return step


@pytest.fixture
def fake_provider() -> type[FakeProvider]:
    return FakeProvider
