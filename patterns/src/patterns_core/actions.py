"""What a detector or the tracker decided for one candidate on one day; the engine turns it into an Event."""

from __future__ import annotations

from dataclasses import dataclass, field

from patterns_core.events import EventType, Stage, TerminalReason


@dataclass(frozen=True)
class Action:
    event_type: EventType
    stage: Stage
    detail: str = ""
    terminal_reason: TerminalReason | None = None
    fields: dict = field(default_factory=dict)  # Event price / result fields set by this action
