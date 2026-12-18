"""Pure rules for the downtime exit backfill (paper/testing mode only). Nothing here trades or calls the AI."""

from __future__ import annotations

import dataclasses
import datetime as dt
from decimal import Decimal

from event_desk import calendar, exits, settings
from event_desk.backfill_types import Bar, PositionState, SimFill, Trigger
from event_desk.ibkr import PAPER_PORT

BAR_MINUTES = 5


def backfill_enabled(cfg: dict) -> bool:
    """True only when the flag is on AND the desk is in paper_submit or log_only mode on the IB Gateway paper port."""
    if not bool((cfg.get("downtime_backfill") or {}).get("enabled", False)):
        return False
    ex = cfg.get("execution") or {}
    if ex.get("mode") not in ("paper_submit", "log_only"):
        return False
    try:
        return int(ex.get("port")) == PAPER_PORT
    except (TypeError, ValueError):
        return False


def outage_id_for(gap_start: dt.datetime) -> str:
    return "out_" + gap_start.strftime("%Y%m%dT%H%M%SZ")


def find_gap(
    last_connected_utc: dt.datetime | None, now_utc: dt.datetime, min_gap_minutes: int
) -> tuple[dt.datetime, dt.datetime] | None:
    """(last_connected, now) when the silence exceeds min_gap_minutes; None otherwise or without a heartbeat."""
    if last_connected_utc is None:
        return None
    if now_utc - last_connected_utc > dt.timedelta(minutes=min_gap_minutes):
        return (last_connected_utc, now_utc)
    return None


def initial_peak(pos: PositionState, bars_before_gap: list[Bar]) -> Decimal:
    """The peak to start the replay from: the recorded one, else the highest high since entry (never below cost)."""
    if pos.peak is not None:
        return pos.peak
    peak = pos.avg_cost
    for b in bars_before_gap:
        if b.start >= pos.entry_utc and _is_rth_bar(b) and b.h > peak:
            peak = b.h
    return peak


def _is_rth_bar(b: Bar) -> bool:
    day = b.start.astimezone(settings.NY).date()
    if not calendar.is_trading_day(day):
        return False
    open_utc, close_utc = calendar.session_bounds_utc(day)
    return b.start >= open_utc and b.start + dt.timedelta(minutes=BAR_MINUTES) <= close_utc


def _last_close(bars: list[Bar], at: dt.datetime, fallback: Decimal) -> Decimal:
    """Close of the latest bar that had ended by `at` (the replay's stand-in for a mark when no bar triggered)."""
    best: Bar | None = None
    for b in bars:
        if b.start + dt.timedelta(minutes=BAR_MINUTES) <= at and _is_rth_bar(b) and (best is None or b.start > best.start):
            best = b
    return best.c if best else fallback


def find_triggers(
    pos: PositionState,
    bars: list[Bar],
    *,
    gap_start: dt.datetime,
    gap_end: dt.datetime,
    cfg: dict,
    spent: dict[tuple[str, str, str], dt.datetime],
    peak: Decimal,
) -> list[Trigger]:
    """Replay check_position_exits over completed 5m RTH bars in the gap; chronological, one per (reason, NY date)."""
    default_stop, take_profit_pct, inverse_cap = exits._exit_params(cfg)
    stop_pct = exits._effective_stop_pct({"stop_pct": pos.stop_pct}, default_stop)
    max_days = exits._max_holding_days({"holding_days": pos.holding_days}, pos.side, inverse_cap)
    cost = pos.avg_cost
    start_peak = peak
    step = dt.timedelta(minutes=BAR_MINUTES)
    found: list[Trigger] = []
    seen: set[tuple[str, str]] = set()

    def emit(reason: str, ny_day: dt.date, when: dt.datetime, mark: Decimal, peak_now: Decimal, detail: str) -> None:
        key = (reason, ny_day.isoformat())
        if key in seen:
            return
        sp = spent.get((pos.symbol, reason, ny_day.isoformat()))
        if sp is not None and sp <= when:
            return
        seen.add(key)
        found.append(Trigger(pos.symbol, reason, ny_day.isoformat(), when, mark, peak_now, detail))

    if cost > 0:
        for b in sorted(bars, key=lambda x: x.start):
            if b.start < gap_start or b.start + step > gap_end or not _is_rth_bar(b):
                continue
            when = b.start + step
            ny_day = b.start.astimezone(settings.NY).date()
            if stop_pct > 0:
                stop_level = cost * (Decimal(1) - Decimal(str(stop_pct)) / Decimal(100))
                if b.l <= stop_level:
                    emit("STOP_LOSS", ny_day, when, b.l, peak, f"bar low {b.l} <= stop {stop_level} (-{stop_pct}%, cost {cost})")
                elif peak > cost:
                    trail = peak * (Decimal(1) - Decimal(str(stop_pct)) / Decimal(100))
                    if b.l <= trail:
                        emit("TRAILING_STOP", ny_day, when, b.l, peak, f"bar low {b.l} <= trail {trail} (peak {peak}, -{stop_pct}%)")
            if take_profit_pct > 0:
                tp_level = cost * (Decimal(1) + Decimal(str(take_profit_pct)) / Decimal(100))
                if b.h >= tp_level:
                    emit("TAKE_PROFIT", ny_day, when, b.h, peak, f"bar high {b.h} >= target {tp_level} (+{take_profit_pct}%)")
            if b.h > peak:
                peak = b.h

    def peak_at(when: dt.datetime) -> Decimal:
        # the peak known at `when`: the starting peak plus RTH gap bars already complete by then
        pk = start_peak
        for b in bars:
            if b.start >= gap_start and b.start + step <= when and _is_rth_bar(b) and b.h > pk:
                pk = b.h
        return pk

    anchor = pos.time_anchor  # an accepted plan update: the time rule counts from its anchor (day 1)
    entry_day = anchor if anchor is not None else pos.entry_utc.astimezone(settings.NY).date()
    lead = exits._eod_lead_minutes(cfg)
    if max_days <= 0:
        last_day = None
    elif anchor is not None:
        last_day = exits._last_planned_day_from(anchor, max_days)
    else:
        last_day = exits._last_planned_day(pos.entry_utc, max_days)
    day = gap_start.astimezone(settings.NY).date()
    last_gap_day = gap_end.astimezone(settings.NY).date()
    while day <= last_gap_day:
        if calendar.is_trading_day(day) and max_days > 0 and pos.entry_order_ref:
            midnight = dt.datetime.combine(day, dt.time(0), tzinfo=settings.NY).astimezone(dt.timezone.utc)
            if gap_start <= midnight <= gap_end:
                elapsed = exits._trading_days_elapsed(entry_day, day)
                if elapsed >= max_days:
                    emit(
                        "TIME_STOP", day, midnight, _last_close(bars, midnight, cost), peak_at(midnight),
                        f"held {elapsed} trading days (max {max_days})",
                    )
            if lead > 0 and last_day is not None and day >= last_day:
                start, end = exits._eod_window(day, lead)
                when = max(start, gap_start)
                if when < end and when <= gap_end and pos.entry_utc < start:
                    emit(
                        "EOD_EXIT", day, when, _last_close(bars, when, cost), peak_at(when),
                        f"last planned day (max {max_days} days): exit before the close",
                    )
        day += dt.timedelta(days=1)

    found.sort(key=lambda t: t.trigger_utc)
    return found


def _utc(t: dt.datetime, name: str) -> dt.datetime:
    if t.tzinfo is None:
        raise ValueError(f"{name} must be timezone-aware")
    return t.astimezone(dt.timezone.utc)


def _session_rth_bars(bars_by_session: dict[str, list[Bar]], day: dt.date) -> list[Bar]:
    """RTH bars of session `day` only (NY date must equal `day`), starts normalised to UTC, sorted."""
    norm = [dataclasses.replace(b, start=_utc(b.start, "bar.start")) for b in bars_by_session.get(day.isoformat(), [])]
    return sorted((b for b in norm if _is_rth_bar(b) and b.start.astimezone(settings.NY).date() == day), key=lambda b: b.start)


_SUPERSEDED = "SUPERSEDED_BY_LIVE"
_NO_DATA = "NOT_SIMULATED_NO_DATA"


def simulated_fill(
    trigger_utc: dt.datetime,
    decision_utc: dt.datetime,
    bars_by_session: dict[str, list[Bar]],
    gap_end: dt.datetime,
) -> tuple[SimFill | None, str]:
    """Simulated price/time of an AI SELL decided at `decision_utc` (spec 5.8, ruling R14).

    Returns (fill, "") or (None, reason): SUPERSEDED_BY_LIVE (live desk was back first) or
    NOT_SIMULATED_NO_DATA (bars missing/truncated). `trigger_utc` is informational only.
    In RTH: open of the first bar starting at/after the decision; if none, the last bar's close at session close,
    allowed only when that bar really is the session's final bar. Outside RTH: open of the next session's first bar,
    which must start at the session open. Bar times are normalised to UTC. A fill is never before the decision;
    the session-close case fills at close_utc, which is after the decision.
    """
    decision_utc = _utc(decision_utc, "decision_utc")
    gap_end = _utc(gap_end, "gap_end")
    if decision_utc >= gap_end:
        return None, _SUPERSEDED
    ny_day = decision_utc.astimezone(settings.NY).date()
    if calendar.is_trading_day(ny_day):
        open_utc, close_utc = calendar.session_bounds_utc(ny_day)
        if open_utc <= decision_utc < close_utc:
            bars = _session_rth_bars(bars_by_session, ny_day)
            nxt = next((b for b in bars if b.start >= decision_utc), None)
            if nxt is not None:
                fill = SimFill(nxt.start, nxt.o, "next_5m_open")
            elif bars and bars[-1].start + dt.timedelta(minutes=BAR_MINUTES) == close_utc and decision_utc >= bars[-1].start:
                fill = SimFill(close_utc, bars[-1].c, "last_bar_close")
            else:
                return None, _NO_DATA
            if fill.fill_utc < decision_utc:
                raise ValueError(f"simulated fill {fill.fill_utc.isoformat()} precedes decision_utc {decision_utc.isoformat()}")
            return (None, _SUPERSEDED) if fill.fill_utc >= gap_end else (fill, "")
        target = ny_day if decision_utc < open_utc else calendar.next_trading_day(ny_day)
    else:
        target = calendar.next_trading_day(ny_day)
    target_open, _ = calendar.session_bounds_utc(target)
    if target_open >= gap_end:
        return None, _SUPERSEDED
    bars = _session_rth_bars(bars_by_session, target)
    if not bars or bars[0].start != target_open:
        return None, _NO_DATA
    fill = SimFill(target_open, bars[0].o, "next_session_open")
    if fill.fill_utc < decision_utc:
        raise ValueError(f"simulated fill {fill.fill_utc.isoformat()} precedes decision_utc {decision_utc.isoformat()}")
    return fill, ""


def sell_gate(
    *,
    symbol: str,
    held: dict[str, Decimal],
    already_sold: set[str],
    tools_used: int,
    require_tool: bool,
    kill_switch_on: bool,
) -> tuple[bool, str]:
    """Decide whether an AI SELL during replay counts. Returns (ok, reason); reason is "" when ok.

    `tools_used` must be the count of valid verifying tool calls (as risk.py counts them). Quantity capping stays
    with the caller: simulated qty = min(proposed_qty or held, held); `proposed_qty` None or 0 means "all held",
    matching store.py's SELL cap.
    """
    if held.get(symbol, Decimal(0)) <= 0:
        return False, "NOT_HELD"
    if symbol in already_sold:
        return False, "ALREADY_SIMULATED"
    if require_tool and tools_used <= 0:
        return False, "NO_TOOL"
    if kill_switch_on:
        return False, "KILL_SWITCH"
    return True, ""
