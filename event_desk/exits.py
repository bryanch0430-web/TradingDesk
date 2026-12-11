"""Position exit monitor: stop-loss and holding-days time-stop discipline.

Enqueues idempotent POSITION_EXIT events into DeskStore when a held position breaches its
decision stop_pct or exceeds its intended holding_days (protecting against 3x volatility decay).
On the last planned trading day it also asks for an exit shortly before the close (EOD_EXIT).
"""

from __future__ import annotations

import datetime as dt
import logging
from decimal import Decimal, InvalidOperation

from event_desk import calendar, settings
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
    return entry["stop_pct"] if (entry and entry.get("stop_pct")) else default_stop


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
) -> tuple[str | None, str | None]:
    """(EOD_EXIT detail, None) when the pre-close exit should fire now; (None, why it was held back) when a check
    stopped it; (None, None) when it simply does not apply now."""
    lead = _eod_lead_minutes(cfg)
    if lead <= 0 or max_days <= 0 or session != "RTH" or not entry.get("entry_utc"):
        return None, None
    if not calendar.is_trading_day(ny_date):
        return None, None
    entry_utc = settings.parse_utc(entry["entry_utc"])
    last_day = _last_planned_day(entry_utc, max_days)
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
    return f"計畫持有 {max_days} 個交易日，今天是最後一天{over}：收盤 {close_ny}（紐約）前出場，避免持倉過夜", None


def _eod_followup(*, sym: str, qty: Decimal, ny_date: dt.date, now_utc: dt.datetime, store: store_mod.DeskStore) -> None:
    """After today's close: warn once when a position that was asked to exit before the close is still held."""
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
            f"still holding {qty} after the close (EOD_EXIT event status {ev.get('status')}); the next-day TIME_STOP asks again",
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


def _latest_entry_for_symbol(store: store_mod.DeskStore, symbol: str) -> dict | None:
    """Find the most recent filled/submitted BUY order and its decision parameters."""
    sym = symbol.upper()
    orders = store.list_orders(symbol=sym, limit=20)
    for o in orders:
        if o["action"] != "BUY" or o["status"] not in ("FILLED", "PARTIALLY_FILLED", "SUBMITTED", "PRE_SUBMITTED"):
            continue
        detail = store.get_research_detail(o["research_id"])
        stop_pct = None
        holding_days = None
        playbook = None
        if detail:
            for dec in detail.get("decisions") or []:
                if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                    stop_pct = float(dec.get("stop_pct") or 0)
                    holding_days = int(dec.get("holding_days") or 0)
                    playbook = dec.get("playbook")
                    break
        entry_ts = o.get("first_fill_utc") or o.get("sent_utc") or o.get("created_utc")
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": entry_ts,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
            "playbook": playbook,
        }
    return None


def check_position_exits(
    *,
    holdings_snapshot: dict,
    store: store_mod.DeskStore,
    market_data: MarketDataService,
    cfg: dict,
    now_utc: dt.datetime,
    is_replay: bool = False,
) -> list[dict]:
    """Evaluate held positions against stop_pct and holding_days, enqueuing POSITION_EXIT events."""
    positions = holdings_snapshot.get("positions") or []
    if not positions:
        return []

    default_stop, take_profit_pct, inverse_cap_days = _exit_params(cfg)
    etf_meta = {e.symbol: e for e in cfg.get("etfs") or []}

    sess = calendar.session_info(now_utc)
    ny_date = now_utc.astimezone(settings.NY).date()
    enqueued: list[dict] = []

    for p in positions:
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

        stop_pct = _effective_stop_pct(entry, default_stop)
        triggered: list[tuple[str, str]] = []
        peak_px: Decimal | None = None

        if mark_px is not None and avg_cost > 0:
            entry_key = str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{avg_cost}"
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
            entry_ny_date = settings.parse_utc(entry["entry_utc"]).astimezone(settings.NY).date()
            elapsed = _trading_days_elapsed(entry_ny_date, ny_date)
            max_days = _max_holding_days(entry, etf_meta[sym].side, inverse_cap_days)
            if max_days > 0 and elapsed >= max_days:
                triggered.append(
                    (
                        "TIME_STOP",
                        f"已持有 {elapsed} 交易日 (上限 {max_days} 日)，觸發時間停損以避免槓桿耗損",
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
                    )
                    if eod:
                        triggered.append(("EOD_EXIT", eod))
                    elif held_back:
                        _log_once(sym, ny_date, held_back)
                    _eod_followup(sym=sym, qty=qty, ny_date=ny_date, now_utc=now_utc, store=store)
                except Exception as exc:
                    logger.warning("EOD exit check for %s failed: %s", sym, exc)

        for reason_code, detail in triggered:
            payload = {
                "symbol": sym,
                "reason_code": reason_code,
                "detail": detail,
                "quantity": str(qty),
                "avg_cost": str(avg_cost),
                "peak_price": str(peak_px) if peak_px is not None else None,
                "mark_price": str(mark_px) if mark_px is not None else None,
                "mark_source": mark_src,
                "entry_order_ref": entry["order_ref"] if entry else None,
                "entry_research_id": entry["research_id"] if entry else None,
            }
            ins, ev_id = store.ingest_exit_event(
                symbol=sym,
                reason_code=reason_code,
                detail=detail,
                payload=payload,
                now_utc=now_utc,
                market_session=sess["session"],
                replay_mode=is_replay,
            )
            if ins and ev_id:
                enqueued.append({"event_id": ev_id, "symbol": sym, "reason_code": reason_code, "detail": detail})

    return enqueued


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
    stop_pct = _effective_stop_pct(entry, default_stop)

    def q2(v: Decimal | None) -> str | None:
        return str(v.quantize(_CENT)) if v is not None else None

    out: dict = {
        "symbol": sym,
        "avg_cost": q2(cost) if cost > 0 else None,
        "stop_pct": stop_pct,
        "stop_source": "decision" if (entry and entry.get("stop_pct")) else "default",
        "take_profit_pct": take_profit_pct,
    }
    if cost > 0:
        entry_key = str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{cost}"
        peak = store.get_position_watermark(sym, entry_key)
        s = Decimal(str(stop_pct)) / Decimal(100)
        out["stop_level"] = q2(cost * (Decimal(1) - s)) if stop_pct > 0 else None
        out["peak_price"] = q2(peak)
        out["trailing_stop_level"] = q2(peak * (Decimal(1) - s)) if (stop_pct > 0 and peak and peak > cost) else None
        tp = Decimal(str(take_profit_pct)) / Decimal(100)
        out["take_profit_level"] = q2(cost * (Decimal(1) + tp)) if take_profit_pct > 0 else None
    ny_date = now_utc.astimezone(settings.NY).date()
    if entry and entry.get("entry_utc"):  # the monitor applies a time stop only when it knows the entry
        max_days = _max_holding_days(entry, etf.side if etf else "", inverse_cap_days)
        elapsed = _trading_days_elapsed(settings.parse_utc(entry["entry_utc"]).astimezone(settings.NY).date(), ny_date)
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
                last_day = _last_planned_day(entry_utc, max_days)
                start, _ = _eod_window(last_day, lead)
                out["last_planned_day"] = last_day.isoformat()
                # None: bought inside that window, so the monitor skips EOD_EXIT and the next-day TIME_STOP applies
                out["exit_by_utc"] = start.isoformat(timespec="seconds") if entry_utc < start else None
            except Exception as exc:
                logger.info("EOD exit plan for %s unavailable: %s", sym, exc)
    if market_data is not None and cost > 0:
        mark, src = _mark_price(sym, market_data, now_utc, calendar.session_info(now_utc)["session"], ny_date, False)
        if mark is not None:
            out.update(
                {"mark_price": q2(mark), "mark_source": src, "unrealized_pct": q2((mark / cost - Decimal(1)) * Decimal(100))}
            )
    return out
