"""Pure rules for the downtime exit backfill (paper/testing mode only). Nothing here trades or calls the AI."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import calendar, exits, settings
from event_desk.backfill_types import Bar, PositionState, Trigger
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

    entry_day = pos.entry_utc.astimezone(settings.NY).date()
    lead = exits._eod_lead_minutes(cfg)
    last_day = exits._last_planned_day(pos.entry_utc, max_days) if max_days > 0 else None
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
