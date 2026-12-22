"""A per-question record of everything the agents did, rendered by the UI."""

from dataclasses import dataclass, field
from typing import Any, Literal

Kind = Literal["verdict", "check", "reasoning", "tool_call", "tool_result", "answer", "refusal", "error"]


@dataclass
class Event:
    source: str  # "Defender", "Climate agent", "Answer checker" or "Router"
    kind: Kind
    title: str
    data: Any = None


@dataclass
class Trace:
    question: str
    mode: str
    events: list[Event] = field(default_factory=list)

    def add(self, source: str, kind: Kind, title: str, data: Any = None) -> None:
        self.events.append(Event(source, kind, title, data))

    @property
    def final(self) -> Event | None:
        return next((e for e in reversed(self.events) if e.kind in ("answer", "refusal", "error")), None)
