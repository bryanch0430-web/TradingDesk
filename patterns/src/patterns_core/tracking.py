"""Outcome tracking after BREAKOUT / SIGNAL (PATTERNS_SPEC.md v0.5 section 6.3). Frozen at go-live.

The tracker never feeds back into detection (rule P7).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from patterns_core import sessions
from patterns_core.actions import Action
from patterns_core.bars import Bar
from patterns_core.definitions import Definitions
from patterns_core.events import EventType, Stage, TerminalReason
from patterns_core.numeric import in_context, q_price, q_ratio
from patterns_core.state import Candidate

ENTRY_WAIT_DAYS = 5  # section 6.3: wait at most 5 trading days for the entry bar
MISSING_TOLERANCE = 5  # section 9.2: 5 consecutive missing trading days end the item


def _results(c: Candidate, exit_price: Decimal | None, entry_idx: int | None, ti: int, r1, entry_ref) -> dict:
    out = {
        "tp1_reached": c.tp1_reached,
        "tp2_reached": c.tp2_reached,
        "bars_to_tp1": c.bars_to_tp1,
        "bars_to_tp2": c.bars_to_tp2,
        "same_bar_ambiguous": False,
        "exit_price": exit_price,
        "realized_r": None,
        "sessions_held": None,
    }
    if exit_price is not None:
        out["realized_r"] = q_ratio((exit_price - entry_ref) / r1)
        out["sessions_held"] = ti - entry_idx + 1
    return out


@in_context
def step(c: Candidate, bar: Bar | None, t: dt.date, defs: Definitions, missing: int) -> list[Action]:
    """One trading day for a candidate past its trigger. ``missing``: consecutive trading days without a
    bar ending at t (0 when t has a bar). ``bar`` is adjusted as of t."""
    ti = sessions.index(t)
    actions: list[Action] = []
    entry_ref, r1, tp1, tp2, entry_date = c.entry_ref, c.r1, c.tp1, c.tp2, c.entry_date
    if entry_date is None:
        if bar is None:
            if ti - sessions.index(c.trigger_date) >= ENTRY_WAIT_DAYS:
                return [
                    Action(EventType.TERMINAL, Stage.DATA_ENDED, terminal_reason=TerminalReason.NO_ENTRY_BAR)
                ]
            return []
        entry_ref = q_price(bar.open)
        if entry_ref <= c.stop_loss:
            return [
                Action(
                    EventType.TERMINAL,
                    Stage.NO_ENTRY,
                    terminal_reason=TerminalReason.GAP_BELOW_STOP,
                    fields={"entry_ref": entry_ref},
                )
            ]
        r1 = entry_ref - c.stop_loss
        tp1, tp2 = q_price(entry_ref + 2 * r1), q_price(entry_ref + 3 * r1)
        entry_date = t
        actions.append(
            Action(
                EventType.ENTRY_REF_RECORDED,
                Stage.TRACKING,
                fields={
                    "entry_ref": entry_ref,
                    "r1": r1,
                    "tp1": tp1,
                    "tp2": tp2,
                    "risk_pct_actual": q_ratio(r1 / entry_ref),
                },
            )
        )
        # INTERPRETATION: the entry action records the levels; the checks below see them on day e too.
        c = _with_entry(c, entry_ref, r1, tp1, tp2, entry_date)
    elif bar is None:  # check 1
        if missing >= MISSING_TOLERANCE:
            return [
                Action(
                    EventType.TERMINAL,
                    Stage.DATA_ENDED,
                    terminal_reason=TerminalReason.MISSING_BARS,
                    fields=_results(c, None, None, ti, r1, entry_ref),
                )
            ]
        return []
    ei = sessions.index(entry_date)
    last_idx = ei + defs.outcome_horizon_bars - 1
    open_, high, low, close = q_price(bar.open), q_price(bar.high), q_price(bar.low), q_price(bar.close)
    stop = c.stop_loss
    if ti > ei and open_ <= stop:  # check 2
        actions.append(
            _terminal(c, Stage.FAILED, TerminalReason.STOP_GAP, open_, ei, ti, r1, entry_ref, False)
        )
        return actions
    if low <= stop:  # check 3
        ambiguous = (not c.tp1_reached and high >= tp1) or (not c.tp2_reached and high >= tp2)
        actions.append(
            _terminal(c, Stage.FAILED, TerminalReason.STOP_HIT, stop, ei, ti, r1, entry_ref, ambiguous)
        )
        return actions
    reached1, reached2 = c.tp1_reached, c.tp2_reached
    days = ti - ei + 1  # INTERPRETATION: counted like sessions_held, e itself is day 1
    b1, b2 = c.bars_to_tp1, c.bars_to_tp2
    if not reached1 and high >= tp1:  # check 4
        reached1, b1 = True, days
        actions.append(
            Action(
                EventType.TP_REACHED,
                Stage.TRACKING,
                detail="TP1",
                fields={"tp_level": 1, "tp1_reached": True, "bars_to_tp1": days},
            )
        )
    if not reached2 and high >= tp2:
        reached2, b2 = True, days
        actions.append(
            Action(
                EventType.TP_REACHED,
                Stage.TRACKING,
                detail="TP2",
                fields={"tp_level": 2, "tp2_reached": True, "bars_to_tp2": days},
            )
        )
    if ti >= last_idx:  # check 5, rolled forward to the first bar day on or after the last day
        done = Candidate(**{**c.__dict__, "tp1_reached": reached1, "tp2_reached": reached2})
        done.bars_to_tp1, done.bars_to_tp2 = b1, b2
        actions.append(
            _terminal(done, Stage.HORIZON_END, TerminalReason.HORIZON, close, ei, ti, r1, entry_ref, False)
        )
    return actions


def _with_entry(c: Candidate, entry_ref, r1, tp1, tp2, entry_date) -> Candidate:
    copy = Candidate(**c.__dict__)
    copy.entry_ref, copy.r1, copy.tp1, copy.tp2, copy.entry_date = entry_ref, r1, tp1, tp2, entry_date
    return copy


def _terminal(c, stage, reason, exit_price, ei, ti, r1, entry_ref, ambiguous) -> Action:
    fields = _results(c, exit_price, ei, ti, r1, entry_ref)
    fields["same_bar_ambiguous"] = ambiguous
    return Action(EventType.TERMINAL, stage, terminal_reason=reason, fields=fields)
