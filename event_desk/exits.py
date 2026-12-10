"""Position exit monitor: stop-loss and holding-days time-stop discipline.

Enqueues idempotent POSITION_EXIT events into DeskStore when a held position breaches its
decision stop_pct or exceeds its intended holding_days (protecting against 3x volatility decay).
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from event_desk import calendar, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService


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
        if detail:
            for dec in detail.get("decisions") or []:
                if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                    stop_pct = float(dec.get("stop_pct") or 0)
                    holding_days = int(dec.get("holding_days") or 0)
                    break
        entry_ts = o.get("first_fill_utc") or o.get("sent_utc") or o.get("created_utc")
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": entry_ts,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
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

    prof_cfg = cfg.get("profitability", {})
    default_stop = float(prof_cfg.get("default_trailing_stop_pct", 6.0))
    take_profit_pct = float(prof_cfg.get("default_take_profit_pct", 12.0))
    inverse_cap_days = int(prof_cfg.get("inverse_max_holding_days", 3))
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

        # Current mark price: fresh quote if RTH & available, else latest daily close
        mark_px: Decimal | None = None
        mark_src = "daily_close"
        if sess["session"] == "RTH" and not is_replay:
            q = market_data.get_quote(sym, now_utc, is_replay=False)
            if q.available and not q.is_delayed and q.bid and q.bid > 0:
                mark_px = q.bid
                mark_src = "live_bid"
        if mark_px is None:
            bars = market_data.get_daily_bars(sym, as_of_date=ny_date)
            if bars:
                mark_px = bars[-1].c

        stop_pct = entry["stop_pct"] if (entry and entry.get("stop_pct")) else default_stop
        triggered: list[tuple[str, str]] = []
        peak_px: Decimal | None = None

        if mark_px is not None and avg_cost > 0:
            entry_key = str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{avg_cost}"
            peak_px = store.update_position_watermark(sym, entry_key, mark_px, avg_cost, now_utc)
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
            max_days = int(entry.get("holding_days") or 0)
            if etf_meta[sym].side == "SHORT" and (max_days <= 0 or max_days > inverse_cap_days):
                max_days = inverse_cap_days
            if max_days > 0 and elapsed >= max_days:
                triggered.append(
                    (
                        "TIME_STOP",
                        f"已持有 {elapsed} 交易日 (上限 {max_days} 日)，觸發時間停損以避免槓桿耗損",
                    )
                )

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
