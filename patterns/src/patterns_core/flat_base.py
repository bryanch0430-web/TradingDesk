"""Flat Base state machine (PATTERNS_SPEC.md v0.10 section 6.1; creation rule from v0.9/v0.10).

All inputs are bars adjusted as of t (the last bar is t) and every comparison uses quantized values.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from patterns_core import sessions
from patterns_core.actions import Action
from patterns_core.bars import Bar
from patterns_core.definitions import Definitions
from patterns_core.events import EventType, Stage, TerminalReason
from patterns_core.numeric import in_context, q_price, q_ratio
from patterns_core.state import Candidate

TIGHT_RANGE_BELOW = Decimal("0.05")  # section 9.2 fixed constants (E's provisional values)
TIGHT_ATR_PCT_BELOW = Decimal("0.01")


@dataclass(frozen=True)
class PivotLimit:
    """Section 6.1 creation item 2: where the pivot bar p may lie, and when creation may happen."""

    pivot_on_or_after: dt.date | None = None  # after a breakout: p not before the breakout day
    pivot_after: dt.date | None = None  # after INVALIDATED: p after the termination day
    create_after: dt.date | None = None  # after EXPIRED / DATA_ENDED: creation after the termination day

    def allows_pivot(self, p: dt.date) -> bool:
        if self.pivot_on_or_after is not None and p < self.pivot_on_or_after:
            return False
        return not (self.pivot_after is not None and p <= self.pivot_after)


@dataclass(frozen=True)
class BaseWindow:
    start: dt.date
    length: int
    base_high: Decimal
    base_low: Decimal
    depth: Decimal


@in_context
def depth(base_high: Decimal, base_low: Decimal) -> Decimal:
    return q_ratio((base_high - base_low) / base_high)


@in_context
def find_base(bars: Sequence[Bar], defs: Definitions, limit: PivotLimit | None = None) -> BaseWindow | None:
    """Section 6.1 creation items 1 and 2 (v0.10).

    1. p = the bar with the highest (quantized) high among the last base_max_bars bars including t; ties
       go to the most recent bar. Window [p, t]; base_high = High(p); base_low = lowest low in the window.
       Needs t - p + 1 >= base_min_bars and depth <= max_base_depth_pct.
    2. p is found first; if it breaks the re-creation limit there is no base today (no other bar is
       tried as the pivot)."""
    look = bars[-defs.base_max_bars :]
    if not look:
        return None
    best = 0
    best_high = q_price(look[0].high)
    for i in range(1, len(look)):
        h = q_price(look[i].high)
        if h >= best_high:  # ">=": the most recent of equal highs
            best, best_high = i, h
    window = look[best:]
    if len(window) < defs.base_min_bars:
        return None
    low = q_price(min(b.low for b in window))
    d = depth(best_high, low)
    if d > defs.max_base_depth_pct:
        return None
    if limit is not None and not limit.allows_pivot(window[0].date):
        return None
    return BaseWindow(window[0].date, len(window), best_high, low, d)


def creation_limits(previous: Candidate | None) -> PivotLimit:
    """Section 6.1 creation item 2 (v0.10), for the stock's previous Flat Base candidate.
    A candidate that broke out uses the breakout rule whatever happened in tracking afterwards (P7)."""
    if previous is None:
        return PivotLimit()
    if previous.trigger_date is not None:
        return PivotLimit(pivot_on_or_after=previous.trigger_date)
    if previous.stage == Stage.INVALIDATED:
        return PivotLimit(pivot_after=previous.terminal_date)
    # EXPIRED and DATA_ENDED: no limit on the window, creation only after the termination day
    return PivotLimit(create_after=previous.terminal_date)


def pivot_age(c: Candidate, t: dt.date) -> int | None:
    """Section 8 pivot_age_bars: trading days the current pivot has held, both ends included."""
    if c.pivot_date is None:
        return None
    return sessions.index(t) - sessions.index(c.pivot_date) + 1


def tight_range(base_depth_pct: Decimal | None, atr_pct: Decimal | None = None) -> bool | None:
    """Section 8 tight_range (v0.11): base_depth_pct < 0.05 or atr_pct < 0.01, on quantized values.
    A label only. INTERPRETATION: an unknown part counts as unknown (true if the other part is true,
    otherwise empty), so a missing value is never replaced by another value (section 8)."""
    parts = [
        None if base_depth_pct is None else base_depth_pct < TIGHT_RANGE_BELOW,
        None if atr_pct is None else atr_pct < TIGHT_ATR_PCT_BELOW,
    ]
    if True in parts:
        return True
    return None if None in parts else False


@in_context
def display_stop(bars: Sequence[Bar], defs: Definitions) -> Decimal:
    """Lowest low of the last stop_lookback_bars bars up to and including t (sections 6.3 and 7)."""
    return q_price(min(b.low for b in bars[-defs.stop_lookback_bars :]))


@in_context
def stage_for(close: Decimal, pivot: Decimal, defs: Definitions) -> Stage:
    near = q_price(pivot * (1 - defs.near_pivot_pct))
    return Stage.NEAR_PIVOT if q_price(close) >= near else Stage.FORMING


def expiry_due(c: Candidate, t: dt.date, defs: Definitions) -> bool:
    """Item 4 with 到期順延: base_max_bars trading days have passed since creation (calendar count), so
    the first bar day from created + base_max_bars + 1 onwards expires the candidate."""
    return sessions.index(t) >= sessions.index(c.created) + defs.base_max_bars + 1


@in_context
def update(c: Candidate, bars: Sequence[Bar], t: dt.date, defs: Definitions) -> list[Action]:
    """Daily update on a day after the creation day that has a bar (items 1-5, in order)."""
    bar = bars[-1]
    close, high, low = q_price(bar.close), q_price(bar.high), q_price(bar.low)
    pivot = c.base_high  # base_high as of t-1
    if close > pivot:  # item 1 wins even if the same bar also breaks base_low
        return [
            Action(
                EventType.BREAKOUT,
                Stage.BREAKOUT,
                fields={
                    "pivot_price": pivot,
                    "base_high": c.base_high,
                    "stop_loss": display_stop(bars, defs),
                },
            )
        ]
    if low < c.base_low:  # item 2
        return [Action(EventType.TERMINAL, Stage.INVALIDATED, terminal_reason=TerminalReason.BASE_LOW_BROKEN)]
    out: list[Action] = []
    base_high = c.base_high
    if high > base_high:  # item 3
        base_high = high
        out.append(
            Action(
                EventType.PIVOT_UPDATED, c.stage, fields={"base_high": base_high, "pivot_price": base_high}
            )
        )
        if depth(base_high, c.base_low) > defs.max_base_depth_pct:
            out.append(
                Action(EventType.TERMINAL, Stage.INVALIDATED, terminal_reason=TerminalReason.DEPTH_EXCEEDED)
            )
            return out
    if expiry_due(c, t, defs):  # item 4 (item 1 did not fire)
        out.append(Action(EventType.TERMINAL, Stage.EXPIRED, terminal_reason=TerminalReason.MAX_AGE))
        return out
    new_stage = stage_for(close, base_high, defs)  # item 5, with the updated base_high
    if new_stage != c.stage:
        out.append(Action(EventType.STAGE_CHANGE, new_stage, detail=str(new_stage)))
    return out
