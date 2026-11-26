"""Shared helpers for the step-4 tests (hand-made bars only)."""

from __future__ import annotations

import datetime as dt

from patterns_core import engine, sessions
from patterns_core.definitions import DEFAULTS
from patterns_core.events import Event, EventType, Pattern
from patterns_core.universe import PRESETS
from synthetic import Tape

FIXED_CLOCK = dt.datetime(2030, 1, 1, tzinfo=dt.UTC)
FB_ONLY = frozenset({Pattern.FLAT_BASE})
PP_ONLY = frozenset({Pattern.POCKET_PIVOT})


def ctx(start: dt.date, patterns=FB_ONLY, **kw) -> engine.Context:
    return engine.Context(
        DEFAULTS,
        PRESETS["universe_v1_pilot"],
        start=start,
        exclusion=frozenset({"QQQ"}),
        enabled_patterns=patterns,
        clock=kw.pop("clock", lambda: FIXED_CLOCK),
        **kw,
    )


def base_tape() -> tuple[Tape, dt.date]:
    """260-bar exponential uptrend to 100, then the caller adds the base. Returns (tape, first base day)."""
    t = Tape()
    t.uptrend()
    return t, t.next_day


def flat_base_tape(c="99", h="100.5", low="95") -> tuple[Tape, dt.date]:
    """Uptrend to 100, a pivot bar with high 101, then 24 bars with high ``h`` (< 101). The window [p, t]
    first has base_min_bars = 25 bars on the last bar, so the Flat Base is created on ``t.last_day``.
    Returns (tape, run start) with the run starting two trading days before the creation day."""
    t = Tape()
    t.uptrend()
    t.pivot_base(c=c, h=h, low=low)
    return t, sessions.at(sessions.index(t.last_day) - 2)


def run_tape(t: Tape, start: dt.date, patterns=FB_ONLY, symbol="TEST", splits=(), **kw) -> list[Event]:
    sd = engine.SymbolData(f"{symbol}|1", symbol, tuple(t.bars), tuple(splits))
    return engine.run([sd], [], ctx(start, patterns, **kw), t.last_day)


def of_type(events, event_type: EventType) -> list[Event]:
    return [e for e in events if e.event_type == event_type]


def day_after(d: dt.date, n: int = 1) -> dt.date:
    return sessions.at(sessions.index(d) + n)
