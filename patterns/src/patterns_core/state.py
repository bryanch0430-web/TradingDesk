"""Candidate state rebuilt only from the event list (PATTERNS_SPEC.md v0.5 section 8).

``apply`` is the single place where an event changes state; the engine uses it both to rebuild state
from earlier days and to update state while it emits the current day's events, so the two can never
disagree.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from patterns_core.events import TERMINAL_STAGES, Event, EventType, Pattern, Stage
from patterns_core.numeric import in_context, q_price


@dataclass
class Candidate:
    candidate_id: str
    symbol_key: str
    symbol: str
    pattern: Pattern
    created: dt.date
    window_start: dt.date | None
    preexisting: bool
    stage: Stage
    base_high: Decimal | None = None
    base_low: Decimal | None = None
    pivot_price: Decimal | None = None
    stop_loss: Decimal | None = None
    pivot_date: dt.date | None = None  # bar of the current pivot (creation: p; then each PIVOT_UPDATED day)
    trigger_date: dt.date | None = None  # BREAKOUT / SIGNAL day
    entry_date: dt.date | None = None
    entry_ref: Decimal | None = None
    r1: Decimal | None = None
    tp1: Decimal | None = None
    tp2: Decimal | None = None
    tp1_reached: bool = False
    tp2_reached: bool = False
    bars_to_tp1: int | None = None
    bars_to_tp2: int | None = None
    terminal_date: dt.date | None = None

    @property
    def terminal(self) -> bool:
        return self.stage in TERMINAL_STAGES

    @property
    def forming(self) -> bool:
        """Flat Base created, not broken out, not terminated (section 6.1 「形成中」)."""
        return self.pattern == Pattern.FLAT_BASE and self.trigger_date is None and not self.terminal

    @property
    def triggered(self) -> bool:
        """Past BREAKOUT / SIGNAL and not terminated: awaiting entry or tracking."""
        return self.trigger_date is not None and not self.terminal


def _window_start(candidate_id: str) -> dt.date:
    # "<symbol_key>|FLAT_BASE|<window start>|<created>"; symbol_key itself contains "|"
    return dt.date.fromisoformat(candidate_id.rsplit("|", 2)[1])


@in_context
def apply(state: dict[str, Candidate], e: Event) -> None:
    c = state.get(e.candidate_id)
    if e.event_type == EventType.CREATED:
        state[e.candidate_id] = Candidate(
            candidate_id=e.candidate_id,
            symbol_key=e.symbol_key,
            symbol=e.symbol,
            pattern=e.pattern,
            created=e.bar_date,
            window_start=e.window_start if e.window_start is not None else _window_start(e.candidate_id),
            preexisting=e.preexisting,
            stage=e.stage,
            base_high=e.base_high,
            base_low=e.base_low,
            pivot_price=e.pivot_price,
            stop_loss=e.stop_loss,
        )
        state[e.candidate_id].pivot_date = state[e.candidate_id].window_start
        return
    if e.event_type == EventType.SIGNAL:
        state[e.candidate_id] = Candidate(
            candidate_id=e.candidate_id,
            symbol_key=e.symbol_key,
            symbol=e.symbol,
            pattern=e.pattern,
            created=e.bar_date,
            window_start=None,
            preexisting=e.preexisting,
            stage=Stage.SIGNAL,
            stop_loss=e.stop_loss,
            trigger_date=e.bar_date,
        )
        return
    if c is None:
        raise ValueError(f"event {e.event_type} for unknown candidate {e.candidate_id}")
    if e.event_type == EventType.STAGE_CHANGE:
        c.stage = e.stage
    elif e.event_type == EventType.PIVOT_UPDATED:
        c.base_high = e.base_high
        c.pivot_price = e.pivot_price
        c.pivot_date = e.bar_date
    elif e.event_type == EventType.BREAKOUT:
        c.stage = Stage.BREAKOUT
        c.trigger_date = e.bar_date
        c.stop_loss = e.stop_loss
        c.pivot_price = e.pivot_price
    elif e.event_type == EventType.ENTRY_REF_RECORDED:
        c.stage = Stage.TRACKING
        c.entry_date = e.bar_date
        c.entry_ref = e.entry_ref
        c.r1 = e.r1 if e.r1 is not None else e.entry_ref - c.stop_loss
        c.tp1, c.tp2 = e.tp1, e.tp2
    elif e.event_type == EventType.TP_REACHED:
        if e.tp_level == 1:
            c.tp1_reached, c.bars_to_tp1 = True, e.bars_to_tp1
        else:
            c.tp2_reached, c.bars_to_tp2 = True, e.bars_to_tp2
    elif e.event_type == EventType.SPLIT_RESCALE:
        for name in ("base_high", "base_low", "pivot_price", "stop_loss", "entry_ref", "tp1", "tp2"):
            value = getattr(e, name)
            if value is not None:
                setattr(c, name, value)
        if e.r1 is not None:
            c.r1 = e.r1
        elif c.r1 is not None:
            c.r1 = q_price(c.r1 * e.split_from / e.split_to)
    elif e.event_type == EventType.TERMINAL:
        c.stage = e.stage
        c.terminal_date = e.bar_date
    else:  # pragma: no cover - all types handled above
        raise ValueError(e.event_type)


def rebuild(events: Iterable[Event]) -> dict[str, Candidate]:
    state: dict[str, Candidate] = {}
    for e in events:
        apply(state, e)
    return state
