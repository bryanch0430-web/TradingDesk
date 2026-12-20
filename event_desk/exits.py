"""Position exit monitor: stop-loss and holding-days time-stop discipline.

Enqueues idempotent POSITION_EXIT events into DeskStore when a held position breaches its
decision stop_pct or exceeds its intended holding_days (protecting against 3x volatility decay).
On the last planned trading day it also asks for an exit shortly before the close (EOD_EXIT).
"""

from __future__ import annotations

import datetime as dt
import json
import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path

from event_desk import calendar, exit_incident, order_state, release_guard, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

logger = logging.getLogger(__name__)

# Pre-close exit (EOD_EXIT): on a position's last planned trading day the monitor asks the AI to exit before the
# close instead of holding overnight; the next-day TIME_STOP stays as the backstop (its own dedupe key).
DEFAULT_EOD_EXIT_MINUTES = 15
EOD_EXIT_LAST_MINUTES = 2  # no new EOD_EXIT in the last 2 minutes: an AI run (p95 ~50 s) plus a DAY LMT would not finish
EOD_SNAPSHOT_MAX_AGE_S = 120  # the one EOD_EXIT a day is never spent on a stale or disconnected holdings snapshot
EOD_FOLLOWUP_MINUTES = 5  # after the close + this, warn once if a position asked to exit is still held
_eod_logged: set[tuple[str, str, str]] = set()


def _trading_days_elapsed(entry_date: dt.date, current_date: dt.date) -> int:
    if current_date <= entry_date:
        return 0
    count = 0
    cur = entry_date + dt.timedelta(days=1)
    while cur <= current_date:
        if calendar.is_trading_day(cur):
            count += 1
        cur += dt.timedelta(days=1)
    return count


def _exit_params(cfg: dict) -> tuple[float, float, int]:
    """(default stop %, take-profit %, inverse max holding days) from desk.toml [profitability]."""
    prof_cfg = cfg.get("profitability", {})
    return (
        float(prof_cfg.get("default_trailing_stop_pct", 6.0)),
        float(prof_cfg.get("default_take_profit_pct", 12.0)),
        int(prof_cfg.get("inverse_max_holding_days", 3)),
    )


def _effective_stop_pct(entry: dict | None, default_stop: float) -> float:
    """The stop % the exit rules use (cee5a6b): the entry decision's stop_pct (a negative one turns the price stop off),
    else the default. The one place the live monitor, the plan view and the backfill take it from."""
    return entry["stop_pct"] if (entry and entry.get("stop_pct")) else default_stop


def _stop_source(entry: dict | None, default_stop: float) -> str:
    """'decision' when the entry's own stop is the one used, else 'default' (plan view label; cee5a6b)."""
    return "decision" if (entry and entry.get("stop_pct")) else "default"


def _watermark_key(entry: dict | None, avg_cost: object) -> str:
    """The high-watermark row key (cee5a6b): the entry's order_ref, else "cost:{avg_cost}"."""
    return str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{avg_cost}"


def _max_holding_days(entry: dict | None, side: str, inverse_cap_days: int) -> int:
    max_days = int((entry or {}).get("holding_days") or 0)
    if side == "SHORT" and (max_days <= 0 or max_days > inverse_cap_days):
        max_days = inverse_cap_days
    return max_days


def _eod_lead_minutes(cfg: dict) -> int:
    """[profitability] eod_exit_minutes_before_close: 0 turns it off; missing or outside 5-120 means 15."""
    raw = cfg.get("profitability", {}).get("eod_exit_minutes_before_close", DEFAULT_EOD_EXIT_MINUTES)
    if isinstance(raw, bool):
        return DEFAULT_EOD_EXIT_MINUTES
    try:
        mins = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_EOD_EXIT_MINUTES
    if mins == 0:
        return 0
    return mins if 5 <= mins <= 120 else DEFAULT_EOD_EXIT_MINUTES


def _last_planned_day(entry_utc: dt.datetime, max_days: int) -> dt.date:
    """The max_days-th trading day counting the entry day as day 1 (holding_days=1 -> the entry day itself)."""
    day = calendar.next_trading_day(entry_utc.astimezone(settings.NY).date(), inclusive=True)
    for _ in range(max_days - 1):
        day = calendar.next_trading_day(day)
    return day


def _last_planned_day_from(anchor: dt.date, max_days: int) -> dt.date:
    """The max_days-th trading day counting the plan-update anchor (a New York date) as day 1, the convention of
    _last_planned_day for an entry (holding_days=1 -> the anchor day itself)."""
    day = calendar.next_trading_day(anchor, inclusive=True)
    for _ in range(max_days - 1):
        day = calendar.next_trading_day(day)
    return day


PLAN_SOURCE_ENTRY = "entry"
PLAN_SOURCE_UPDATE = "update"


def _entry_utc_or_none(entry: dict | None) -> dt.datetime | None:
    raw = (entry or {}).get("entry_utc")
    if not raw:
        return None
    try:
        return settings.parse_utc(raw)
    except (TypeError, ValueError):
        return None


def time_rule(
    entry: dict | None, side: str, inverse_cap_days: int, anchor: dt.date | None = None, holding_days: int | None = None
) -> tuple[dt.date | None, int, dt.date | None]:
    """(anchor, max_days, last planned day) of the time rule (TIME_STOP / EOD_EXIT) of a held position.

    No plan update (anchor or holding_days None): exactly the entry rule (_max_holding_days from the entry date). With a
    plan update: holding_days counted from the anchor (day 1). The effective last planned day is min(anchor-based day, any
    cap that applied before) (R2): for a SHORT (inverse) fund the inverse cap counted from the ENTRY date
    (inverse_max_holding_days) still binds; when the anchor-based day would be later, the entry rule with that cap is
    returned (anchor None), exactly the pre-feature rule, so no update can hold an inverse fund one day longer. The last
    planned day is None when the entry time is unknown or there is no time rule (max_days <= 0). Never raises: when a
    day cannot be computed (e.g. the calendar fails) the entry rule is returned with no last planned day, so the price
    exits evaluated after it are never stopped and no update can extend the plan."""
    entry_utc = _entry_utc_or_none(entry)
    entry_max = _max_holding_days(entry, side, inverse_cap_days)
    try:
        if anchor is None or holding_days is None or isinstance(holding_days, bool) or int(holding_days) <= 0:
            last = _last_planned_day(entry_utc, entry_max) if (entry_utc is not None and entry_max > 0) else None
            return None, entry_max, last
        n = int(holding_days)
        last = _last_planned_day_from(anchor, n) if entry_utc is not None else None
        if side == "SHORT" and inverse_cap_days > 0:
            if entry_utc is None:
                return None, entry_max, None
            cap_last = _last_planned_day(entry_utc, inverse_cap_days)
            if last is None or last > cap_last:
                return None, inverse_cap_days, cap_last
        return anchor, n, last
    except Exception as exc:  # noqa: BLE001 - a time-rule failure must never stop the price exits
        logger.warning("time rule unavailable (%s); the entry rule is used without a last planned day", exc)
        return None, entry_max, None


def plan_overlay(store: store_mod.DeskStore, sym: str, entry: dict | None, avg_cost: object, as_of_utc: dt.datetime | None = None) -> dict | None:
    """The accepted plan updates (store.plan_update_overlay) of the held position's entry: keyed by the entry key
    _watermark_key gives (the entry's order_ref, else cost:{avg_cost}), so an update of an older entry never applies to a
    newer position of the same symbol. With as_of_utc only updates created at or before it. None when there is none or
    when it cannot be read (logged; the entry plan then applies, as before plan updates existed)."""
    reader = getattr(store, "plan_update_overlay", None)
    if reader is None:
        return None
    try:
        return reader(sym, _watermark_key(entry, avg_cost), as_of_utc=as_of_utc)
    except Exception:
        logger.exception("plan update of %s could not be read; the entry plan is used", sym)
        return None


def effective_plan(
    *,
    store: store_mod.DeskStore,
    symbol: str,
    entry: dict | None,
    avg_cost: object,
    default_stop: float,
    side: str,
    inverse_cap_days: int,
    as_of_utc: dt.datetime | None = None,
) -> dict:
    """The EFFECTIVE exit plan of a held position: the Phase 2 entry (entry_params, unchanged) overlaid by the newest
    accepted plan update of the same entry key, per field. The live exit monitor, the plan view (position_plan, so the
    API and the AI's preload) and the downtime backfill (with as_of_utc) all read it.

    stop_pct: the newest update that set a stop, else _effective_stop_pct (the entry's stop, else the default). An update
    can only have tightened the stop; as a second guard the smaller of the two is used when the entry stop is on.
    Time rule (time_rule): with an update that set holding_days, TIME_STOP and the EOD_EXIT last planned day count from
    that update's anchor_ny_date (day 1) with its holding_days, but never later than any cap that applied before (the
    inverse cap counted from the entry date); else from the entry date with the entry's holding_days. No update: exactly
    the entry plan. "last_day" is the effective last planned day (None: no time rule / entry time unknown)."""
    sym = str(symbol or "").upper()
    ov = plan_overlay(store, sym, entry, avg_cost, as_of_utc)
    stop_row = (ov or {}).get("stop")
    time_row = (ov or {}).get("time")
    entry_stop = _effective_stop_pct(entry, default_stop)
    stop_pct = entry_stop
    stop_source = _stop_source(entry, default_stop)
    if stop_row is not None:
        try:
            upd = float(Decimal(str(stop_row["stop_pct"])))
        except (InvalidOperation, TypeError, ValueError):
            upd = None
        if upd is not None and upd > 0:
            stop_pct = min(upd, entry_stop) if entry_stop > 0 else upd
            stop_source = PLAN_SOURCE_UPDATE
    upd_anchor: dt.date | None = None
    upd_days: int | None = None
    if time_row is not None:
        try:
            upd_anchor = dt.date.fromisoformat(str(time_row["anchor_ny_date"]))
            upd_days = int(time_row["holding_days"])
            if upd_days <= 0:
                raise ValueError("holding_days <= 0")
        except (TypeError, ValueError):
            logger.error("plan update %s of %s has an unusable anchor / holding_days; the entry time rule is used", time_row.get("id"), sym)
            upd_anchor, upd_days = None, None
    anchor, max_days, last_day = time_rule(entry, side, inverse_cap_days, upd_anchor, upd_days)
    return {
        "entry_key": _watermark_key(entry, avg_cost),
        "stop_pct": stop_pct,
        "stop_source": stop_source,
        "anchor": anchor,
        "max_days": max_days,
        "last_day": last_day,
        "overlay": ov,
        "plan_source": PLAN_SOURCE_UPDATE if ov else PLAN_SOURCE_ENTRY,
    }


def plan_update_summary(ov: dict | None) -> dict | None:
    """Read-only summary of a plan_overlay for the plan view, the AI's preload and the API."""
    if not ov:
        return None
    latest = ov.get("latest") or {}
    stop = ov.get("stop")
    time_row = ov.get("time")
    return {
        "research_id": latest.get("research_id"),
        "created_utc": latest.get("created_utc"),
        "reason_code": latest.get("reason_code"),
        "updates_count": ov.get("count"),
        "holding_days": time_row.get("holding_days") if time_row else None,
        "anchor_ny_date": time_row.get("anchor_ny_date") if time_row else None,
        "holding_set_by_research_id": time_row.get("research_id") if time_row else None,
        "stop_pct": stop.get("stop_pct") if stop else None,
        "stop_set_by_research_id": stop.get("research_id") if stop else None,
        "prev_holding_days": latest.get("prev_holding_days"),
        "prev_stop_pct": latest.get("prev_stop_pct"),
    }


def _eod_window(day: dt.date, lead_min: int) -> tuple[dt.datetime, dt.datetime]:
    """(start, end) UTC of the pre-close exit window on trading day `day`, from the real XNYS close (early closes too)."""
    _, close_utc = calendar.session_bounds_utc(day)
    return close_utc - dt.timedelta(minutes=lead_min), close_utc - dt.timedelta(minutes=EOD_EXIT_LAST_MINUTES)


def _log_once(sym: str, ny_date: dt.date, msg: str, level: int = logging.INFO) -> None:
    key = (sym, ny_date.isoformat(), msg)
    if key not in _eod_logged:
        _eod_logged.add(key)
        logger.log(level, "EOD exit %s %s: %s", sym, ny_date.isoformat(), msg)


def _sell_working(sym: str, store: store_mod.DeskStore, holdings_snapshot: dict) -> bool:
    """A desk SELL still active, or any SELL open at the broker, for this symbol."""
    if any(o.get("action") == "SELL" for o in store.list_orders(statuses=store_mod.ACTIVE_ORDER_STATUSES, symbol=sym)):
        return True
    return any(
        str(o.get("symbol") or "").upper() == sym and str(o.get("action") or "").upper() == "SELL"
        for o in holdings_snapshot.get("open_orders") or []
    )


def _eod_exit_detail(
    *,
    sym: str,
    entry: dict,
    max_days: int,
    cfg: dict,
    now_utc: dt.datetime,
    ny_date: dt.date,
    session: str,
    holdings_snapshot: dict,
    store: store_mod.DeskStore,
    anchor: dt.date | None = None,
) -> tuple[str | None, str | None]:
    """(EOD_EXIT detail, None) when the pre-close exit should fire now; (None, why it was held back) when a check
    stopped it; (None, None) when it simply does not apply now. With an accepted plan update (anchor), the last planned
    day counts from the anchor; the "entry inside today's window" check still uses the entry time."""
    lead = _eod_lead_minutes(cfg)
    if lead <= 0 or max_days <= 0 or session != "RTH" or not entry.get("entry_utc"):
        return None, None
    if not calendar.is_trading_day(ny_date):
        return None, None
    entry_utc = settings.parse_utc(entry["entry_utc"])
    last_day = _last_planned_day(entry_utc, max_days) if anchor is None else _last_planned_day_from(anchor, max_days)
    if ny_date < last_day:
        return None, None
    start, end = _eod_window(ny_date, lead)
    if not (start <= now_utc < end):
        return None, None
    if entry_utc >= start:
        return None, "entry was made inside today's pre-close window; the next-day TIME_STOP applies"
    taken = holdings_snapshot.get("taken_utc")
    age_s = (now_utc - settings.parse_utc(taken)).total_seconds() if taken else None
    if str(holdings_snapshot.get("connection_status") or "") != "CONNECTED" or age_s is None or age_s > EOD_SNAPSHOT_MAX_AGE_S:
        return None, "holdings snapshot is stale or not CONNECTED; retrying on the next poll"
    if _sell_working(sym, store, holdings_snapshot):
        return None, "a SELL order is already working"
    close_ny = (end + dt.timedelta(minutes=EOD_EXIT_LAST_MINUTES)).astimezone(settings.NY).strftime("%H:%M")
    over = "（已超過計畫）" if ny_date > last_day else ""
    if anchor is not None:
        return f"新計畫自 {anchor.isoformat()} 起持有 {max_days} 個交易日，今天是最後一天{over}：收盤 {close_ny}（紐約）前出場，避免持倉過夜", None
    return f"計畫持有 {max_days} 個交易日，今天是最後一天{over}：收盤 {close_ny}（紐約）前出場，避免持倉過夜", None


def _eod_followup(
    *, sym: str, qty: Decimal, ny_date: dt.date, now_utc: dt.datetime, store: store_mod.DeskStore, last_day: dt.date | None = None
) -> None:
    """After today's close: warn once when a position that was asked to exit before the close is still held. When an
    accepted plan update moved the last planned day past today (last_day), the next-day TIME_STOP does not ask again:
    the warning names the new last planned day instead."""
    if not calendar.is_trading_day(ny_date):
        return
    _, close_utc = calendar.session_bounds_utc(ny_date)
    if now_utc < close_utc + dt.timedelta(minutes=EOD_FOLLOWUP_MINUTES):
        return
    ev = store.get_event(f"ev_exit_{sym}_EOD_EXIT_{ny_date.isoformat()}")
    if ev:
        _log_once(
            sym,
            ny_date,
            (
                f"still holding {qty} after the close (EOD_EXIT event status {ev.get('status')}); a plan update extended the "
                f"position to {last_day.isoformat()}, whose EOD_EXIT / TIME_STOP asks again"
                if isinstance(last_day, dt.date) and last_day > ny_date
                else f"still holding {qty} after the close (EOD_EXIT event status {ev.get('status')}); the next-day TIME_STOP asks again"
            ),
            logging.WARNING,
        )


def _mark_price(
    sym: str, market_data: MarketDataService, now_utc: dt.datetime, session: str, ny_date: dt.date, is_replay: bool
) -> tuple[Decimal | None, str]:
    """Current mark price: fresh quote if RTH & available, else latest daily close."""
    mark_px: Decimal | None = None
    mark_src = "daily_close"
    if session == "RTH" and not is_replay:
        q = market_data.get_quote(sym, now_utc, is_replay=False)
        if q.available and not q.is_delayed and q.bid and q.bid > 0:
            mark_px = q.bid
            mark_src = "live_bid"
    if mark_px is None:
        bars = market_data.get_daily_bars(sym, as_of_date=ny_date)
        if bars:
            mark_px = bars[-1].c
    return mark_px, mark_src


INCIDENT_SECTION = exit_incident.CONFIG_SECTION  # [exit_incidents] of desk.toml (Phase 3 section A); one name everywhere


def incident_config(cfg: dict | None) -> exit_incident.IncidentConfig:
    """[exit_incidents] of desk.toml; a missing or bad key takes the default (bad values are logged; settings.load logs
    them too and still loads, so they never stop an exit)."""
    section = cfg.get(INCIDENT_SECTION) if isinstance(cfg, dict) else None
    return exit_incident.load_config(section if isinstance(section, dict) else {})


def _decision_params(store: store_mod.DeskStore, research_id: str, sym: str) -> tuple[float | None, int | None, str | None]:
    """(stop_pct, holding_days, playbook) of the run's BUY decision, converted exactly as before Phase 3."""
    detail = store.get_research_detail(research_id)
    if detail:
        for dec in detail.get("decisions") or []:
            if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                return float(dec.get("stop_pct") or 0), int(dec.get("holding_days") or 0), dec.get("playbook")
    return None, None, None


def _parse_or_none(raw: object) -> dt.datetime | None:
    try:
        return settings.parse_utc(raw) if raw else None
    except (TypeError, ValueError):
        return None


def _legacy_entry(store: store_mod.DeskStore, sym: str, as_of_utc: dt.datetime | None) -> dict | None:
    """The entry rule of Phase 2 (cee5a6b), unchanged. Live (as_of_utc None): the newest BUY row in an entry status
    (order_state.ENTRY_SOURCE_STATUSES) among the last 20 orders of the symbol, as exits._latest_entry_for_symbol was.
    As of a time: the newest such BUY row among the last 50 orders whose first fill is at or before it, as
    backfill_state.entry_as_of was."""
    if as_of_utc is None:
        for o in store.list_orders(symbol=sym, limit=20):
            if o["action"] != "BUY" or o["status"] not in order_state.ENTRY_SOURCE_STATUSES:
                continue
            stop_pct, holding_days, playbook = _decision_params(store, o["research_id"], sym)
            return {
                "order_ref": o["order_ref"],
                "research_id": o["research_id"],
                "entry_utc": o.get("first_fill_utc") or o.get("sent_utc") or o.get("created_utc"),
                "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
                "stop_pct": stop_pct,
                "holding_days": holding_days,
                "playbook": playbook,
            }
        return None
    for o in store.list_orders(symbol=sym, limit=50):
        if o["action"] != "BUY" or o["status"] not in order_state.ENTRY_SOURCE_STATUSES:
            continue
        first_fill = o.get("first_fill_utc")
        if not first_fill or settings.parse_utc(first_fill) > as_of_utc:
            continue
        stop_pct, holding_days, playbook = _decision_params(store, o["research_id"], sym)
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": first_fill,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
            "playbook": playbook,
        }
    return None


def entry_params(store: store_mod.DeskStore, symbol: str, as_of_utc: dt.datetime | None = None) -> dict | None:
    """Entry parameters of a held symbol for the exit monitor, the plan view, risk.py's legacy SELL label and (with
    as_of_utc) the downtime backfill: the Phase 2 (cee5a6b) rule only, unchanged (_legacy_entry), None included.
    FIFO lots (store.position_lots) are a derived view for epochs, the incident engine and display; they are never used
    for exit parameters, the watermark key, the plan view or the backfill.

    Known limit (unchanged from Phase 2): the rule finds no entry when more than 20 (live) / 50 (as of) newer order rows
    exist for the symbol, or when the position's own BUY ended CANCELLED / EXPIRED after a partial fill. Then the default
    stop applies and a LONG fund has no TIME_STOP / EOD_EXIT."""
    return _legacy_entry(store, symbol.upper(), as_of_utc)


def _latest_entry_for_symbol(store: store_mod.DeskStore, symbol: str) -> dict | None:
    """The live entry (entry_params without as_of_utc). Name kept for its callers: the exit monitor, the plan view and
    risk.py's legacy SELL label."""
    return entry_params(store, symbol)


def _desk_sell_active(sym: str, store: store_mod.DeskStore) -> bool:
    return any(o.get("action") == "SELL" for o in store.list_orders(statuses=store_mod.ACTIVE_ORDER_STATUSES, symbol=sym))


def _broker_sell_open(sym: str, holdings_snapshot: dict) -> bool:
    return any(
        str(o.get("symbol") or "").upper() == sym and str(o.get("action") or "").upper() == "SELL"
        for o in holdings_snapshot.get("open_orders") or []
    )


def snapshot_connected_and_age(holdings_snapshot: dict | None, now_utc: dt.datetime) -> tuple[bool, float | None]:
    """(CONNECTED ibkr_paper snapshot, age in seconds or None when unreadable)."""
    snap = holdings_snapshot if isinstance(holdings_snapshot, dict) else {}
    connected = snap.get("source") == "ibkr_paper" and str(snap.get("connection_status") or "") == "CONNECTED"
    taken = _parse_or_none(snap.get("taken_utc"))
    return connected, ((now_utc - taken).total_seconds() if taken is not None else None)


def drawdown_halted(holdings_snapshot: dict | None, max_drawdown_pct: object, baseline_path: object) -> bool:
    """Read-only twin of ibkr.check_drawdown for the re-drive bound: never writes the baseline file. No baseline file
    yet is not halted (check_drawdown would write one and pass); anything unreadable counts as halted (fail closed)."""
    try:
        path = Path(str(baseline_path))
        if not path.exists():
            return False
        base = Decimal(str(json.loads(path.read_text(encoding="utf-8"))["net_liquidation"]))
        nlv = Decimal(str((holdings_snapshot or {})["values"]["NetLiquidation"]))
        pct = Decimal(int(max_drawdown_pct))  # type: ignore[call-overload]
    except Exception:
        return True
    return bool(base > 0 and nlv < base * (Decimal(1) - pct / Decimal(100)))


def _drive_incident(
    *,
    store: store_mod.DeskStore,
    sym: str,
    qty: Decimal,
    triggered: list[tuple[str, str]],
    payload_for,
    facts_base: dict,
    icfg: exit_incident.IncidentConfig,
    now_utc: dt.datetime,
    market_session: str,
    holdings_snapshot: dict,
    reasons_evaluated: bool,
) -> list[dict]:
    """The enqueue decision for one held, monitored symbol: exit_incident.drive_decision over its incident."""
    lease_held = facts_base.get("lease_held") is True
    epoch = store.current_epoch(sym)
    epoch_id = epoch["epoch_id"] if epoch else None
    if epoch_id is not None:
        store.adopt_epochless_incident(sym, epoch_id, now_utc)
    inc = store.latest_exit_incident(sym, epoch_id)
    if lease_held and inc is not None and inc["state"] in exit_incident.OPEN_STATES:
        res = store.apply_exit_incident_event(inc["incident_id"], exit_incident.IncidentEvent(exit_incident.EV_ESCALATE_CHECK), now_utc, icfg)
        if res is not None and res.legal:
            inc = store.get_exit_incident(inc["incident_id"]) or inc
    facts = {
        **facts_base,
        "reasons_true_now": [code for code, _ in triggered],
        "broker_qty": qty,
        "active_desk_sell": _desk_sell_active(sym, store),
        "broker_open_sell": _broker_sell_open(sym, holdings_snapshot),
        "pending_exit_event": store.has_pending_exit_event(sym),
        "reasons_evaluated": reasons_evaluated,
    }
    decision = exit_incident.drive_decision(inc, facts, now_utc, icfg)
    common = {
        "symbol": sym,
        "epoch_id": epoch_id,
        "ny_date": decision.ny_date,
        "rth": facts_base.get("rth") is True,
        "session_id": facts_base.get("session_id"),
        "now_utc": now_utc,
        "market_session": market_session,
        "cfg": icfg,
    }
    if decision.action == exit_incident.ENQUEUE_NEW_REASON:
        drive = [(code, detail, payload_for(code, detail)) for code, detail in triggered if code in decision.new_reasons]
        out = store.record_exit_drive(
            drive=drive,
            redrive=False,
            open_new_incident=decision.open_new_incident,
            inherit_reasons_by_date=decision.inherit_reasons_by_date,
            **common,
        )
        # the stored payload of every drive carries the incident_id (store.record_exit_drive); the per-day fallback below
        # (ingest_exit_event, used only when this drive raised) never does, so a plan update cannot bind to it
        return [
            {"event_id": eid, "symbol": sym, "reason_code": code, "detail": detail, "incident_id": out["incident_id"]}
            for eid, code, detail in out["inserted"]
        ]
    if decision.action == exit_incident.REDRIVE and lease_held and triggered:
        code, _ = triggered[0]
        detail = " ｜ ".join(d for _, d in triggered)
        payload = {**payload_for(code, detail), "reason_codes": [c for c, _ in triggered]}
        out = store.record_exit_drive(drive=[(code, detail, payload)], redrive=True, **common)
        return [
            {"event_id": eid, "symbol": sym, "reason_code": c, "detail": d, "redrive": True, "incident_id": out["incident_id"]}
            for eid, c, d in out["inserted"]
        ]
    if decision.action == exit_incident.REDRIVE and lease_held and not triggered and isinstance(decision.sell_review, dict):
        # SELL re-review (exit_incident.SELL_REVIEW_KEY): no reason is true now, the previous AI SELL was not executed for
        # a retryable reason. The event carries the previous reason (model routing as for that reason) and neutral
        # context; it records no reason on the incident and authorizes nothing (risk.py evaluates any SELL afresh).
        m = decision.sell_review
        code = str(m["previous_exit_reason"])
        detail = exit_incident.sell_review_detail(m)
        payload = {**payload_for(code, detail), "reason_codes": [code], "sell_review_retry": True, exit_incident.SELL_REVIEW_KEY: dict(m)}
        out = store.record_exit_drive(drive=[(code, detail, payload)], redrive=True, record_reasons=False, **common)
        iid = out["incident_id"]
        return [
            {"event_id": eid, "symbol": sym, "reason_code": c, "detail": d, "redrive": True, "incident_id": iid, "sell_review_retry": True}
            for eid, c, d in out["inserted"]
        ]
    if (
        inc is not None
        and lease_held
        and decision.action == exit_incident.RESOLVE_POSITION_CLOSED
        and _closed_corroborated(store, inc, holdings_snapshot, now_utc, icfg)
    ):
        store.apply_exit_incident_event(
            inc["incident_id"],
            exit_incident.IncidentEvent(
                exit_incident.EV_POSITION_CLOSED,
                snapshot_connected=facts_base.get("snapshot_connected"),
                snapshot_age_seconds=facts_base.get("snapshot_age_seconds"),
                broker_qty=qty,
            ),
            now_utc,
            icfg,
        )
    elif inc is not None and lease_held and decision.action == exit_incident.RESOLVE_CONDITION_CLEARED:
        store.apply_exit_incident_event(
            inc["incident_id"],
            exit_incident.IncidentEvent(
                exit_incident.EV_CONDITION_CLEARED,
                snapshot_connected=facts_base.get("snapshot_connected"),
                snapshot_age_seconds=facts_base.get("snapshot_age_seconds"),
                sell_active=False,
                reasons_evaluated=True,
            ),
            now_utc,
            icfg,
        )
    return []


def _closed_corroborated(
    store: store_mod.DeskStore,
    inc: dict,
    holdings_snapshot: dict | None,
    now_utc: dt.datetime,
    icfg: exit_incident.IncidentConfig,
    fills: list[dict] | None = None,
) -> bool:
    """store.flat_basis for this incident (two flat snapshots in a row, or one plus the epoch's desk fills), taken after
    the incident opened. A single CONNECTED snapshot with an empty or partial positions list is not enough."""
    basis = store.flat_basis(
        str(inc["symbol"]),
        holdings_snapshot,
        now_utc,
        max_age_seconds=icfg.snapshot_max_age_seconds,
        epoch_id=inc.get("epoch_id"),
        not_before=_parse_or_none(inc.get("opened_utc")),
        fills=fills,
    )
    if basis is None:
        logger.info("exit incident %s %s: flat in one snapshot only; resolution waits for corroboration", inc["incident_id"], inc["symbol"])
        return False
    logger.info("exit incident %s %s: position closed (%s)", inc["incident_id"], inc["symbol"], basis)
    return True


def resolve_closed_incidents(
    store: store_mod.DeskStore, holdings_snapshot: dict | None, now_utc: dt.datetime, icfg: exit_incident.IncidentConfig, skip: set[str] | None = None
) -> list[str]:
    """RESOLVED (POSITION_CLOSED) for every open incident whose symbol a CONNECTED ibkr_paper snapshot no older than
    snapshot_max_age_seconds shows at broker STK quantity <= 0 (absent counts as 0) AND whose flatness is corroborated
    (store.flat_basis: the two most recent snapshots both flat, or the epoch's counted desk fills net to <= 0 with a
    SELL): a sale by the desk or a manual close in TWS, from any open state, ESCALATED included. A disconnected or stale
    snapshot changes nothing; one empty or partial snapshot alone changes nothing. The caller holds the worker lease."""
    taken = store_mod.snapshot_taken_if_fresh(holdings_snapshot, now_utc, icfg.snapshot_max_age_seconds)
    qty = store_mod.snapshot_stk_quantities(holdings_snapshot) if taken is not None else None
    if taken is None or qty is None:
        return []
    age = (now_utc - taken).total_seconds()
    resolved: list[str] = []
    fills: list[dict] | None = None
    for inc in store.list_exit_incidents(open_only=True, limit=100_000):
        sym = str(inc["symbol"]).upper()
        if skip and sym in skip:
            continue
        q = qty.get(sym, Decimal(0))
        if not isinstance(q, Decimal) or q > 0:
            continue
        if fills is None:
            fills = store.counted_fills()
        if not _closed_corroborated(store, inc, holdings_snapshot, now_utc, icfg, fills):
            continue
        res = store.apply_exit_incident_event(
            inc["incident_id"],
            exit_incident.IncidentEvent(exit_incident.EV_POSITION_CLOSED, snapshot_connected=True, snapshot_age_seconds=age, broker_qty=q),
            now_utc,
            icfg,
        )
        if res is not None and res.legal:
            resolved.append(inc["incident_id"])
    return resolved


def check_position_exits(
    *,
    holdings_snapshot: dict,
    store: store_mod.DeskStore,
    market_data: MarketDataService,
    cfg: dict,
    now_utc: dt.datetime,
    is_replay: bool = False,
    guards: dict | None = None,
) -> list[dict]:
    """Evaluate held positions against stop_pct and holding_days, enqueuing POSITION_EXIT events.

    The trigger conditions, price sources, quantities and payloads are those of cee5a6b; only the "enqueue or not"
    decision is exit_incident.drive_decision (Phase 3): a reason true now and not yet enqueued for this NY date is
    enqueued at once (as before, whatever the guards say); a re-drive of a refused, held or failed exit needs every
    bound, among them guards = {"kill_switch": bool, "drawdown_halt": bool, "lease_held": bool} (missing means unknown,
    which refuses re-drives only). Incident state changes other than recording an enqueue need lease_held. Replay keeps
    the per-day enqueue of cee5a6b and never opens an incident."""
    positions_list = holdings_snapshot.get("positions") or []
    use_incidents = not is_replay
    g = guards if isinstance(guards, dict) else {}
    lease_held = g.get("lease_held") is True
    icfg = incident_config(cfg)
    if use_incidents:
        try:
            store.sync_epochs_from_fills(now_utc)
            store.sync_epochs_from_snapshot(holdings_snapshot, now_utc, max_age_seconds=icfg.snapshot_max_age_seconds)
        except Exception:
            logger.exception("position epoch sync failed; exits are still evaluated")

    enqueued: list[dict] = []
    handled: set[str] = set()
    if positions_list:
        enqueued = _evaluate_positions(
            positions_list=positions_list,
            holdings_snapshot=holdings_snapshot,
            store=store,
            market_data=market_data,
            cfg=cfg,
            now_utc=now_utc,
            is_replay=is_replay,
            use_incidents=use_incidents,
            guards=g,
            icfg=icfg,
            handled=handled,
        )
    if use_incidents and lease_held:
        try:
            resolve_closed_incidents(store, holdings_snapshot, now_utc, icfg, skip=handled)
        except Exception:
            logger.exception("exit incident resolution pass failed")
    return enqueued


def _evaluate_positions(
    *,
    positions_list: list,
    holdings_snapshot: dict,
    store: store_mod.DeskStore,
    market_data: MarketDataService,
    cfg: dict,
    now_utc: dt.datetime,
    is_replay: bool,
    use_incidents: bool,
    guards: dict,
    icfg: exit_incident.IncidentConfig,
    handled: set[str],
) -> list[dict]:
    default_stop, take_profit_pct, inverse_cap_days = _exit_params(cfg)
    etf_meta = {e.symbol: e for e in cfg.get("etfs") or []}

    sess = calendar.session_info(now_utc)
    ny_date = now_utc.astimezone(settings.NY).date()
    enqueued: list[dict] = []
    connected, age = snapshot_connected_and_age(holdings_snapshot, now_utc)
    facts_base = {
        "ny_date": ny_date.isoformat(),
        "snapshot_connected": connected,
        "snapshot_age_seconds": age,
        "kill_switch": guards.get("kill_switch"),
        "drawdown_halt": guards.get("drawdown_halt"),
        "lease_held": guards.get("lease_held") is True,
        "rth": sess["session"] == "RTH",
        "session_id": f"{sess['session']}:{sess.get('next_rth_date')}",
        "session_close_utc": sess.get("rth_close_utc"),  # today's regular close (early closes included); None off days
    }

    for p in positions_list:
        sym = str(p.get("symbol") or "").upper()
        if sym not in etf_meta:
            continue
        qty = Decimal(str(p.get("quantity") or 0))
        if qty <= 0:
            continue

        entry = _latest_entry_for_symbol(store, sym)
        avg_cost_raw = p.get("avg_cost") or (entry["entry_price"] if entry else None)
        avg_cost = Decimal(str(avg_cost_raw)) if avg_cost_raw is not None else Decimal("0")

        mark_px, mark_src = _mark_price(sym, market_data, now_utc, sess["session"], ny_date, is_replay)

        # the entry plan overlaid by an accepted plan update of the same entry (none: exactly the entry plan)
        eff = effective_plan(
            store=store,
            symbol=sym,
            entry=entry,
            avg_cost=avg_cost,
            default_stop=default_stop,
            side=etf_meta[sym].side,
            inverse_cap_days=inverse_cap_days,
        )
        stop_pct = eff["stop_pct"]
        triggered: list[tuple[str, str]] = []
        peak_px: Decimal | None = None

        if mark_px is not None and avg_cost > 0:
            entry_key = _watermark_key(entry, avg_cost)
            peak_px = store.update_position_watermark(sym, entry_key, mark_px, avg_cost, now_utc, mark_source=mark_src)
            if stop_pct > 0:
                stop_level = avg_cost * (Decimal(1) - Decimal(str(stop_pct)) / Decimal(100))
                if mark_px <= stop_level:
                    draw_pct = ((mark_px / avg_cost - Decimal(1)) * Decimal(100)).quantize(Decimal("0.01"))
                    triggered.append(
                        (
                            "STOP_LOSS",
                            f"現價 {mark_px} ({mark_src}) 觸及停損 -{stop_pct}% (成本 {avg_cost}, 損益 {draw_pct}%)",
                        )
                    )
                elif peak_px > avg_cost:
                    trail_level = peak_px * (Decimal(1) - Decimal(str(stop_pct)) / Decimal(100))
                    if mark_px <= trail_level:
                        drop_pct = ((mark_px / peak_px - Decimal(1)) * Decimal(100)).quantize(Decimal("0.01"))
                        net_pct = ((mark_px / avg_cost - Decimal(1)) * Decimal(100)).quantize(Decimal("0.01"))
                        triggered.append(
                            (
                                "TRAILING_STOP",
                                (
                                    f"現價 {mark_px} ({mark_src}) 自最高點 {peak_px} 回落 {drop_pct}% "
                                    f"觸及移動停損 -{stop_pct}% (成本 {avg_cost}, 淨損益 {net_pct}%)"
                                ),
                            )
                        )
            if take_profit_pct > 0:
                tp_level = avg_cost * (Decimal(1) + Decimal(str(take_profit_pct)) / Decimal(100))
                if mark_px >= tp_level:
                    gain_pct = ((mark_px / avg_cost - Decimal(1)) * Decimal(100)).quantize(Decimal("0.01"))
                    triggered.append(
                        (
                            "TAKE_PROFIT",
                            f"現價 {mark_px} ({mark_src}) 達停利目標 +{take_profit_pct}% (成本 {avg_cost}, 報酬 +{gain_pct}%)",
                        )
                    )

        if entry and entry.get("entry_utc"):
            anchor = eff["anchor"]
            entry_ny_date = settings.parse_utc(entry["entry_utc"]).astimezone(settings.NY).date()
            elapsed = _trading_days_elapsed(anchor if anchor is not None else entry_ny_date, ny_date)
            max_days = eff["max_days"]
            if max_days > 0 and elapsed >= max_days:
                triggered.append(
                    (
                        "TIME_STOP",
                        f"已持有 {elapsed} 交易日 (上限 {max_days} 日)，觸發時間停損以避免槓桿耗損"
                        if anchor is None
                        else f"新計畫自 {anchor.isoformat()} 起已 {elapsed} 交易日 (上限 {max_days} 日)，觸發時間停損以避免槓桿耗損",
                    )
                )
            if not is_replay:
                try:  # a failure here must never stop the price exits above from being enqueued
                    eod, held_back = _eod_exit_detail(
                        sym=sym,
                        entry=entry,
                        max_days=max_days,
                        cfg=cfg,
                        now_utc=now_utc,
                        ny_date=ny_date,
                        session=sess["session"],
                        holdings_snapshot=holdings_snapshot,
                        store=store,
                        anchor=anchor,
                    )
                    if eod:
                        triggered.append(("EOD_EXIT", eod))
                    elif held_back:
                        _log_once(sym, ny_date, held_back)
                    _eod_followup(sym=sym, qty=qty, ny_date=ny_date, now_utc=now_utc, store=store, last_day=eff["last_day"] if anchor else None)
                except Exception as exc:
                    logger.warning("EOD exit check for %s failed: %s", sym, exc)

        def payload_for(
            reason_code: str, detail: str, _sym=sym, _qty=qty, _avg=avg_cost, _peak=peak_px, _mark=mark_px, _src=mark_src, _entry=entry
        ) -> dict:
            return {
                "symbol": _sym,
                "reason_code": reason_code,
                "detail": detail,
                "quantity": str(_qty),
                "avg_cost": str(_avg),
                "peak_price": str(_peak) if _peak is not None else None,
                "mark_price": str(_mark) if _mark is not None else None,
                "mark_source": _src,
                "entry_order_ref": _entry["order_ref"] if _entry else None,
                "entry_research_id": _entry["research_id"] if _entry else None,
            }

        if use_incidents:
            try:
                enqueued.extend(
                    _drive_incident(
                        store=store,
                        sym=sym,
                        qty=qty,
                        triggered=triggered,
                        payload_for=payload_for,
                        facts_base=facts_base,
                        icfg=icfg,
                        now_utc=now_utc,
                        market_session=sess["session"],
                        holdings_snapshot=holdings_snapshot,
                        reasons_evaluated=mark_px is not None and avg_cost > 0,
                    )
                )
                handled.add(sym)
                continue
            except Exception:
                # never later than cee5a6b: the per-day enqueue below still runs (its daily key dedupes)
                logger.exception("exit incident drive for %s failed; the per-day enqueue is used", sym)

        for reason_code, detail in triggered:
            ins, ev_id = store.ingest_exit_event(
                symbol=sym,
                reason_code=reason_code,
                detail=detail,
                payload=payload_for(reason_code, detail),
                now_utc=now_utc,
                market_session=sess["session"],
                replay_mode=is_replay,
            )
            if ins and ev_id:
                enqueued.append({"event_id": ev_id, "symbol": sym, "reason_code": reason_code, "detail": detail})

    return enqueued


def incident_view(store: store_mod.DeskStore, cfg: dict, holdings_snapshot: dict | None) -> dict:
    """READ-ONLY view of exit incidents for the API (step 2 exposes it; there is no write path). Lists every incident,
    the exit monitor's health and every held broker STK position the monitor does NOT watch (not in the configured
    universe, or excluded by release_guard), from the unfiltered snapshot: symbol and quantity only, no P&L."""
    universe = {e.symbol for e in (cfg or {}).get("etfs") or []}
    qty = store_mod.snapshot_stk_quantities(holdings_snapshot) or {}
    unmonitored = []
    for sym, q in sorted(qty.items()):
        if isinstance(q, Decimal) and q == 0:
            continue
        if sym not in universe or release_guard.is_excluded(sym):
            unmonitored.append({"symbol": sym, "quantity": str(q)})
    keys = (
        "incident_id",
        "symbol",
        "epoch_id",
        "state",
        "reasons",
        "attempts",
        "holds",
        "drive_seq",
        "last_drive_utc",
        "next_review_utc",
        "opened_utc",
        "updated_utc",
        "escalated_utc",
        "resolved_utc",
        "resolution",
        "last_event_id",
        "last_order_ref",
        "last_reason",
    )
    incidents = [{k: inc.get(k) for k in keys} for inc in store.list_exit_incidents(limit=200)]
    return {
        "incidents": incidents,
        "open_count": sum(1 for i in incidents if i["state"] != exit_incident.RESOLVED),
        "escalated": [i["incident_id"] for i in incidents if i["state"] == exit_incident.ESCALATED],
        "unmonitored_positions": unmonitored,
        "monitor_health": store.get_exit_monitor_health(),
        "snapshot_taken_utc": (holdings_snapshot or {}).get("taken_utc"),
    }


_CENT = Decimal("0.01")


def position_plan(
    *,
    symbol: str,
    avg_cost: object,
    store: store_mod.DeskStore,
    cfg: dict,
    now_utc: dt.datetime,
    market_data: MarketDataService | None = None,
) -> dict:
    """Read-only view of the exit rules check_position_exits applies to one held position; never writes.

    Same inputs as the monitor: the entry decision's stop_pct (else default_trailing_stop_pct), the stored high
    watermark, default_take_profit_pct and holding_days (inverse funds capped). With market_data it adds the mark price
    and unrealized % using the monitor's mark rule (live bid in RTH, else the latest daily close)."""
    sym = str(symbol or "").upper()
    default_stop, take_profit_pct, inverse_cap_days = _exit_params(cfg)
    etf = {e.symbol: e for e in cfg.get("etfs") or []}.get(sym)
    entry = _latest_entry_for_symbol(store, sym)
    raw = avg_cost if avg_cost not in (None, "") else (entry["entry_price"] if entry else None)
    try:
        cost = Decimal(str(raw)) if raw is not None else Decimal("0")
    except InvalidOperation:
        cost = Decimal("0")
    eff = effective_plan(
        store=store,
        symbol=sym,
        entry=entry,
        avg_cost=cost,
        default_stop=default_stop,
        side=etf.side if etf else "",
        inverse_cap_days=inverse_cap_days,
    )
    stop_pct = eff["stop_pct"]

    def q2(v: Decimal | None) -> str | None:
        return str(v.quantize(_CENT)) if v is not None else None

    out: dict = {
        "symbol": sym,
        "avg_cost": q2(cost) if cost > 0 else None,
        "stop_pct": stop_pct,
        "stop_source": eff["stop_source"],
        "take_profit_pct": take_profit_pct,
    }
    if cost > 0:
        entry_key = _watermark_key(entry, cost)
        peak = store.get_position_watermark(sym, entry_key)
        s = Decimal(str(stop_pct)) / Decimal(100)
        out["stop_level"] = q2(cost * (Decimal(1) - s)) if stop_pct > 0 else None
        out["peak_price"] = q2(peak)
        out["trailing_stop_level"] = q2(peak * (Decimal(1) - s)) if (stop_pct > 0 and peak and peak > cost) else None
        tp = Decimal(str(take_profit_pct)) / Decimal(100)
        out["take_profit_level"] = q2(cost * (Decimal(1) + tp)) if take_profit_pct > 0 else None
    ny_date = now_utc.astimezone(settings.NY).date()
    if entry and entry.get("entry_utc"):  # the monitor applies a time stop only when it knows the entry
        max_days = eff["max_days"]
        anchor = eff["anchor"]
        start_day = anchor if anchor is not None else settings.parse_utc(entry["entry_utc"]).astimezone(settings.NY).date()
        elapsed = _trading_days_elapsed(start_day, ny_date)
        out.update(
            {
                "entry_utc": entry["entry_utc"],
                "entry_research_id": entry.get("research_id"),
                "entry_playbook": entry.get("playbook"),
                "holding_days": max_days or None,
                "trading_days_held": elapsed,
                "time_stop_due": bool(max_days > 0 and elapsed >= max_days),
            }
        )
        lead = _eod_lead_minutes(cfg)
        if max_days > 0 and lead > 0:
            try:
                entry_utc = settings.parse_utc(entry["entry_utc"])
                last_day = _last_planned_day(entry_utc, max_days) if anchor is None else _last_planned_day_from(anchor, max_days)
                start, _ = _eod_window(last_day, lead)
                out["last_planned_day"] = last_day.isoformat()
                # None: bought inside that window, so the monitor skips EOD_EXIT and the next-day TIME_STOP applies
                out["exit_by_utc"] = start.isoformat(timespec="seconds") if entry_utc < start else None
            except Exception as exc:
                logger.info("EOD exit plan for %s unavailable: %s", sym, exc)
    if eff["overlay"]:  # only when an accepted plan update applies: with none the plan view is exactly as before
        out["plan_source"] = PLAN_SOURCE_UPDATE
        out["plan_update"] = plan_update_summary(eff["overlay"])
    if market_data is not None and cost > 0:
        mark, src = _mark_price(sym, market_data, now_utc, calendar.session_info(now_utc)["session"], ny_date, False)
        if mark is not None:
            out.update(
                {"mark_price": q2(mark), "mark_source": src, "unrealized_pct": q2((mark / cost - Decimal(1)) * Decimal(100))}
            )
    return out
