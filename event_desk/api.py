"""Local HTTP JSON API for the Desk frontend (binds to 127.0.0.1 only).

Uses Python stdlib ThreadingHTTPServer so root `.venv` needs no extra web dependencies.
Also exposes `handle_request(...)` for deterministic in-process testing.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import urllib.parse
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from event_desk import (
    alpaca,
    analytics,
    calendar,
    exits,
    ibkr,
    kline,
    llm,
    macro,
    macro_calendar,
    market_intel,
    mtf,
    news,
    practice,
    release_guard,
    settings,
    status_view,
    taxonomy,
)
from event_desk import commission as commission_mod
from event_desk import ledger as ledger_mod
from event_desk import store as store_mod
from event_desk import trades as trades_mod
from event_desk.market_data import MarketDataService, bars_cooldown_minutes

logger = logging.getLogger(__name__)

Q2 = Decimal("0.01")


def _dec(v) -> Decimal:
    return Decimal(str(v))


def _sma_series(closes: list[Decimal], window: int) -> list[str | None]:
    out: list[str | None] = []
    for i in range(len(closes)):
        if i + 1 < window:
            out.append(None)
        else:
            avg = sum(closes[i + 1 - window : i + 1], Decimal(0)) / Decimal(window)
            out.append(str(avg.quantize(Q2)))
    return out


LIVE_MARK_MAX_AGE_S = 120  # the exit monitor refreshes the mark every 20 s in RTH; older than this -> daily close


def _position_mark(sym: str, store: store_mod.DeskStore, market_data: MarketDataService, now_utc: dt.datetime) -> dict:
    """Latest price for a held symbol: the daily close, replaced by a fresh stored live bid.

    Shared by the overview and the trades routes. Read-only; excluded symbols get no price."""
    price: Decimal | None = None
    price_date: str | None = None
    source: str | None = None
    price_utc: str | None = None
    if release_guard.is_excluded(sym):
        return {"price": None, "source": None, "price_date": None, "price_utc": None}
    bars = market_data.get_daily_bars(sym)
    if bars:
        price, price_date, source = bars[-1].c, bars[-1].d.isoformat(), "daily_close"
    # In RTH the exit monitor stores a live bid every exits_poll_seconds: use it while fresh (no quote call here)
    mark = store.get_latest_mark(sym)
    if mark and mark.get("source") == "live_bid" and mark.get("utc"):
        try:
            age_s = (now_utc - settings.parse_utc(mark["utc"])).total_seconds()
            if -60 <= age_s <= LIVE_MARK_MAX_AGE_S:
                price, source, price_utc = _dec(mark["price"]), "live_bid", mark["utc"]
        except (ValueError, TypeError, ArithmeticError):
            pass
    return {"price": price, "source": source, "price_date": price_date, "price_utc": price_utc}


def _build_overview(
    store: store_mod.DeskStore,
    cfg: dict,
    market_data: MarketDataService,
    now_utc: dt.datetime,
    kill_switch_path: Path,
    baseline_path: Path,
    executor: ibkr.PaperExecutor | None = None,
    force_refresh: bool = False,
) -> dict:
    snap = store.latest_holdings_snapshot()
    if executor is not None and (snap is None or force_refresh):
        try:
            fresh_snap = executor.fetch_snapshot(probe_writable=False)
            store.save_holdings_snapshot(fresh_snap)
            snap = store.latest_holdings_snapshot() or fresh_snap
        except Exception:
            pass
    if snap is None:
        snap = {
            "taken_utc": None,
            "source": "unavailable",
            "account": "",
            "port": int(cfg.get("execution", {}).get("port", ibkr.PAPER_PORT)),
            "readonly_only": True,
            "connection_status": "DISCONNECTED",
            "connection_note": "尚未取得持倉快照；請啟動 worker 或檢查 IBKR Paper Gateway",
            "values": {},
            "positions": [],
            "open_orders": [],
        }

    vals = snap.get("values") or {}
    nlv = _dec(vals.get("NetLiquidation") or 0)
    avail = _dec(vals.get("AvailableFunds") or 0)
    cash = _dec(vals.get("TotalCashValue") or 0)
    reserved_buy = store.active_reserved_notional()

    etf_meta = {e.symbol: e for e in cfg.get("etfs") or []}
    pos_rows = []
    for p in snap.get("positions") or []:
        sym = str(p.get("symbol") or "").upper()
        qty = _dec(p.get("quantity") or 0)
        avg_cost = _dec(p["avg_cost"]) if p.get("avg_cost") is not None else None
        pm = _position_mark(sym, store, market_data, now_utc)
        last_px, last_date, price_source, price_utc = pm["price"], pm["price_date"], pm["source"], pm["price_utc"]
        mv = (qty * last_px).quantize(Q2) if last_px is not None else None
        weight_pct = ((mv / nlv) * Decimal(100)).quantize(Q2) if (mv is not None and nlv > 0) else None
        unr_pnl = (
            ((last_px - avg_cost) * qty).quantize(Q2)
            if (last_px is not None and avg_cost is not None and avg_cost > 0)
            else None
        )
        unr_pnl_pct = (
            ((last_px / avg_cost - 1) * Decimal(100)).quantize(Q2)
            if (last_px is not None and avg_cost is not None and avg_cost > 0)
            else None
        )
        meta = etf_meta.get(sym)
        pos_rows.append(
            {
                "symbol": sym,
                "theme": meta.theme if meta else "",
                "leverage": meta.leverage if meta else None,
                "side": meta.side if meta else "",
                "quantity": str(qty),
                "avg_cost": str(avg_cost) if avg_cost is not None else None,
                "market_price": str(last_px) if last_px is not None else None,
                "price_date": last_date,
                "price_source": price_source,
                "price_utc": price_utc,
                "market_value": str(mv) if mv is not None else None,
                "weight_pct": str(weight_pct) if weight_pct is not None else None,
                "unrealized_pnl": str(unr_pnl) if unr_pnl is not None else None,
                "unrealized_pnl_pct": str(unr_pnl_pct) if unr_pnl_pct is not None else None,
            }
        )

    drawdown = {"baseline": None, "current": str(nlv) if nlv else None, "drawdown_pct": None, "stopped": False}
    if baseline_path.exists():
        try:
            base = _dec(json.loads(baseline_path.read_text(encoding="utf-8"))["net_liquidation"])
            max_dd = int(cfg.get("execution", {}).get("max_drawdown_pct", 30))
            dd_pct = ((base - nlv) / base * Decimal(100)).quantize(Q2) if (base > 0 and nlv > 0) else None
            stopped = bool(base > 0 and nlv > 0 and nlv < base * (Decimal(1) - Decimal(max_dd) / Decimal(100)))
            drawdown = {
                "baseline": str(base),
                "current": str(nlv) if nlv else None,
                "drawdown_pct": str(dd_pct) if dd_pct is not None else None,
                "stopped": stopped,
            }
        except Exception:
            pass

    active_orders = store.list_open_or_reconcile_orders()
    recent_orders = store.list_orders(limit=25)
    sess = calendar.session_info(now_utc, moo_cutoff_minutes=int(cfg.get("execution", {}).get("moo_cutoff_minutes_before_open", 5)))
    acct_cfg = settings.configured_paper_account(cfg)

    return {
        "checked_utc": now_utc.isoformat(timespec="seconds"),
        "snapshot_taken_utc": snap.get("taken_utc"),
        "source": snap.get("source"),
        "account": snap.get("account") or (ibkr.mask(acct_cfg) if acct_cfg else ""),
        "configured_account": ibkr.mask(acct_cfg) if acct_cfg else "",
        "port": snap.get("port"),
        "execution_mode": cfg.get("execution", {}).get("mode", "log_only"),
        "connection_status": snap.get("connection_status"),
        "readonly_only": bool(snap.get("readonly_only")),
        "connection_note": snap.get("connection_note") or "",
        "kill_switch": kill_switch_path.exists(),
        "practice": practice.overview(store, snap),
        "drawdown": drawdown,
        "market_session": sess,
        "currency_info": snap.get("currency_info") or {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
        "account_values": {
            "NetLiquidation": str(nlv),
            "TotalCashValue": str(cash),
            "AvailableFunds": str(avail),
            "ReservedBuyNotional": str(reserved_buy),
            "EffectiveAvailableFunds": str(max(Decimal("0"), avail - reserved_buy).quantize(Q2)),
        },
        "positions": pos_rows,
        "positions_pnl_source": "BROKER_POSITION_SNAPSHOT",  # broker avg_cost vs mark; not a trade ledger
        "pending_orders": active_orders,
        "recent_orders": recent_orders,
        "reconciliation": _reconciliation_view(store),
        "exit_incidents": _exit_incidents_summary(store, cfg, now_utc),
    }


EXIT_INCIDENT_RESOLVED_LOOKBACK_H = 72  # "recently resolved" incidents shown next to the open ones


_EFFECTIVE_PLAN_KEYS = (
    "stop_pct",
    "stop_source",
    "holding_days",
    "trading_days_held",
    "time_stop_due",
    "last_planned_day",
    "exit_by_utc",
    "entry_research_id",
)


def _effective_plans_view(store: store_mod.DeskStore, cfg: dict, snap: dict | None, now_utc: dt.datetime) -> list[dict]:
    """READ-ONLY: the effective exit plan (exits.position_plan, the plan the exit monitor applies) of every held broker
    STK position the monitor watches, with its source: "entry" (the entry decision's plan) or "update" (an accepted plan
    update from an AI HOLD on a time exit, with that update's research_id and created_utc). No price levels here."""
    universe = {e.symbol for e in (cfg or {}).get("etfs") or []}
    out: list[dict] = []
    for p in (snap or {}).get("positions") or []:
        sym = str(p.get("symbol") or "").upper()
        if not sym or sym not in universe or release_guard.is_excluded(sym) or p.get("sec_type") not in (None, "", "STK"):
            continue
        try:
            if Decimal(str(p.get("quantity") or 0)) <= 0:
                continue
            plan = exits.position_plan(symbol=sym, avg_cost=p.get("avg_cost"), store=store, cfg=cfg, now_utc=now_utc)
        except Exception as exc:
            out.append({"symbol": sym, "error": type(exc).__name__})
            continue
        upd = plan.get("plan_update") or None
        out.append(
            {
                "symbol": sym,
                **{k: plan.get(k) for k in _EFFECTIVE_PLAN_KEYS},
                "plan_source": plan.get("plan_source") or exits.PLAN_SOURCE_ENTRY,
                "plan_update_research_id": (upd or {}).get("research_id"),
                "plan_update_created_utc": (upd or {}).get("created_utc"),
                "plan_update": upd,
            }
        )
    return out


def _exit_incidents_view(store: store_mod.DeskStore, cfg: dict, now_utc: dt.datetime) -> dict:
    """READ-ONLY Phase 3 view (GET only; no write path exists for incidents): open exit incidents and those resolved
    in the last EXIT_INCIDENT_RESOLVED_LOOKBACK_H hours, the epoch of every held broker STK symbol, the exit monitor's
    consecutive-failure counter and last error, and the held broker positions the exit monitor does NOT watch.

    release_guard: an excluded symbol never appears by name or quantity in this payload; unmonitored excluded
    positions are reported only as a COUNT (unmonitored_excluded_count). A symbol that is merely outside the configured
    universe is listed with its symbol and quantity only (no price, no P&L)."""
    snap = store.latest_holdings_snapshot()
    base = exits.incident_view(store, cfg, snap)
    named: list[dict] = []
    excluded_count = 0
    for p in base.get("unmonitored_positions") or []:
        if release_guard.is_excluded(p.get("symbol")):
            excluded_count += 1
        else:
            named.append({"symbol": p.get("symbol"), "quantity": p.get("quantity")})
    cutoff = now_utc - dt.timedelta(hours=EXIT_INCIDENT_RESOLVED_LOOKBACK_H)
    shown: list[dict] = []
    for inc in base.get("incidents") or []:
        if inc.get("state") != "RESOLVED":
            shown.append(inc)
            continue
        try:
            if inc.get("resolved_utc") and settings.parse_utc(inc["resolved_utc"]) >= cutoff:
                shown.append(inc)
        except (TypeError, ValueError):
            continue
    epochs: list[dict] = []
    qty = store_mod.snapshot_stk_quantities(snap) or {}
    for sym in sorted(qty):
        if release_guard.is_excluded(sym):
            continue
        q = qty[sym]
        if isinstance(q, Decimal) and q == 0:
            continue
        try:
            cur = store.current_epoch(sym)
            token = store.current_epoch_token(sym)
        except Exception as exc:
            epochs.append({"symbol": sym, "epoch_id": None, "token": None, "error": type(exc).__name__})
            continue
        epochs.append(
            {
                "symbol": sym,
                "epoch_id": (cur or {}).get("epoch_id"),
                "token": token,
                "opened_utc": (cur or {}).get("opened_utc"),
                "source": (cur or {}).get("source"),
            }
        )
    health = base.get("monitor_health") or {}
    return release_guard.scrub(
        {
            "checked_utc": now_utc.isoformat(timespec="seconds"),
            "read_only": True,
            "incidents": shown,
            "effective_plans": _effective_plans_view(store, cfg, snap, now_utc),
            "open_count": sum(1 for i in shown if i.get("state") != "RESOLVED"),
            "escalated": [i["incident_id"] for i in shown if i.get("state") == "ESCALATED"],
            "resolved_lookback_hours": EXIT_INCIDENT_RESOLVED_LOOKBACK_H,
            "epochs": epochs,
            "monitor_health": {
                "ok": health.get("ok"),
                "consecutive_failures": int(health.get("consecutive_failures") or 0),
                "last_error": health.get("last_error"),
                "last_failure_utc": health.get("last_failure_utc"),
                "last_ok_utc": health.get("last_ok_utc"),
            },
            "unmonitored_positions": named,
            "unmonitored_excluded_count": excluded_count,
            "snapshot": {
                "taken_utc": (snap or {}).get("taken_utc"),
                "source": (snap or {}).get("source"),
                "connection_status": (snap or {}).get("connection_status"),
            },
        }
    )


def _exit_incidents_summary(store: store_mod.DeskStore, cfg: dict, now_utc: dt.datetime) -> dict:
    """The overview's copy of _exit_incidents_view without the incident list; an unreadable table never fails the page."""
    try:
        view = _exit_incidents_view(store, cfg, now_utc)
    except Exception as exc:
        return {"available": False, "error": type(exc).__name__}
    return {
        "available": True,
        "open_count": view["open_count"],
        "escalated_count": len(view["escalated"]),
        "monitor_failures": view["monitor_health"]["consecutive_failures"],
        "monitor_last_error": view["monitor_health"]["last_error"],
        "unmonitored_positions": view["unmonitored_positions"],
        "unmonitored_excluded_count": view["unmonitored_excluded_count"],
        "snapshot": view["snapshot"],
    }


def _build_universe(store: store_mod.DeskStore, cfg: dict, market_data: MarketDataService) -> dict:
    prof_cfg = cfg.get("profitability", {})
    max_pct = int(cfg.get("llm", {}).get("max_position_pct", 25))
    target_risk = float(prof_cfg.get("target_daily_risk_pct", 0.75))
    items = []
    for e in cfg.get("etfs") or []:
        bars = market_data.get_daily_bars(e.symbol)
        a = kline.analyze(bars)
        m_status = store.get_market_data_status(e.symbol)
        vp = analytics.symbol_vol_profile(
            bars,
            e.leverage,
            e.side,
            max_position_pct=max_pct,
            target_daily_risk_pct=target_risk,
            use_forecast=analytics.forecast_allowed(e.theme),
        )
        items.append(
            {
                "symbol": e.symbol,
                "leverage": e.leverage,
                "side": e.side,
                "theme": e.theme,
                "asof": a["asof"] if a else (bars[-1].d.isoformat() if bars else None),
                "close": a["features"]["close"] if a else (str(bars[-1].c) if bars else None),
                "chg_1d_pct": a["features"].get("chg_1d_pct") if a else None,
                "trend": a["features"].get("trend") if a else None,
                "alerts": [al["code"] for al in (a["alerts"] if a else [])],
                "ann_vol_pct": vp["ann_vol_pct"],
                "est_weekly_decay_pct": vp["est_weekly_decay_pct"],
                "vol_suggested_pct": vp["suggested_max_pct"],
                "vol_fcst_1d_pct": vp["vol_fcst_1d_pct"],
                "vol_fcst_5d_pct": vp["vol_fcst_5d_pct"],
                "size_vol_source": vp["size_vol_source"],
                "intraday_1m_checked": m_status is not None,
                "intraday_1m_available": bool(m_status["available"]) if m_status else False,
                "intraday_reason": m_status["reason"] if m_status else "尚未查詢（切換至 K 線圖 1 分 K 時檢查）",
            }
        )
    return {"count": len(items), "etfs": items}


def _compute_mtf_for_symbol(
    sym: str,
    store: store_mod.DeskStore,
    cfg: dict,
    market_data: MarketDataService,
    now_utc: dt.datetime,
) -> dict:
    as_of_d = now_utc.astimezone(settings.NY).date()
    daily_bars = market_data.get_daily_bars(sym, as_of_date=as_of_d)
    h1_res = market_data.get_timeframe_bars(sym, "1h", now_utc, limit=80, as_of_utc=now_utc)
    m5_res = market_data.get_timeframe_bars(sym, "5m", now_utc, limit=80, as_of_utc=now_utc)
    return mtf.analyze_mtf(
        sym,
        daily_bars,
        h1_res.bars,
        m5_res.bars,
        cfg=cfg,
        as_of_utc=now_utc,
        h1_meta={"source": h1_res.source, "delayed": h1_res.delayed},
        m5_meta={"source": m5_res.source, "delayed": m5_res.delayed},
    )


def _build_chart(
    symbol: str,
    timeframe: str,
    limit: int,
    store: store_mod.DeskStore,
    cfg: dict,
    market_data: MarketDataService,
    now_utc: dt.datetime,
) -> dict:
    sym = symbol.upper()
    if release_guard.is_excluded(sym):
        return {"error": f"excluded symbol {sym}", "_status": 404}
    etfs = {e.symbol: e for e in cfg.get("etfs") or []}
    if sym not in etfs:
        return {"error": f"unknown symbol {sym}", "_status": 404}
    meta = etfs[sym]
    markers = store.get_chart_markers(sym)
    mtf_summary = _compute_mtf_for_symbol(sym, store, cfg, market_data, now_utc)

    if timeframe in ("1m", "5m", "1h"):
        res = market_data.get_timeframe_bars(sym, timeframe, now_utc, limit=limit + 25, as_of_utc=now_utc)
        sma20 = mtf.sma_series([_dec(b["close"]) for b in res.bars], 20)
        vwap_all = mtf.vwap_series(res.bars) if timeframe in ("1m", "5m") else [None] * len(res.bars)
        bars_tail = res.bars[-limit:]
        sma_tail = sma20[-limit:]
        vwap_tail = vwap_all[-limit:]
        return {
            "symbol": sym,
            "theme": meta.theme,
            "leverage": meta.leverage,
            "side": meta.side,
            "timeframe": timeframe,
            "available": res.available,
            "delayed": res.delayed,
            "source": res.source,
            "timezone": res.timezone,
            "updated_utc": res.updated_utc,
            "unavailable_reason": res.reason,
            "mtf": mtf_summary,
            "bars": [
                {
                    "time": b["bar_utc"],
                    "open": b["open"],
                    "high": b["high"],
                    "low": b["low"],
                    "close": b["close"],
                    "volume": b["volume"],
                    "sma20": s20,
                    "vwap": vw,
                }
                for b, s20, vw in zip(bars_tail, sma_tail, vwap_tail, strict=True)
            ],
            "markers": markers,
            "watches": store.list_kline_watches(status="ACTIVE", symbol=sym),
            "position": _position_overlay(sym, store, cfg, now_utc),
        }

    bars = market_data.get_daily_bars(sym)
    closes = [b.c for b in bars]
    sma20 = _sma_series(closes, 20)
    sma50 = _sma_series(closes, 50)
    if limit > 0:
        bars = bars[-limit:]
        sma20 = sma20[-limit:]
        sma50 = sma50[-limit:]
    cache_file = settings.PRICES / f"{sym}.json"
    updated_utc = None
    if cache_file.exists():
        try:
            updated_utc = json.loads(cache_file.read_text(encoding="utf-8")).get("fetched_utc")
        except Exception:
            updated_utc = None
    return {
        "symbol": sym,
        "theme": meta.theme,
        "leverage": meta.leverage,
        "side": meta.side,
        "timeframe": "1d",
        "available": bool(bars),
        "delayed": False,
        "source": "massive_daily_cache",
        "timezone": "America/New_York",
        "updated_utc": updated_utc or (bars[-1].d.isoformat() if bars else None),
        "unavailable_reason": "" if bars else f"{sym} 尚無日線資料",
        "mtf": mtf_summary,
        "bars": [
            {
                "time": b.d.isoformat(),
                "open": str(b.o),
                "high": str(b.h),
                "low": str(b.lo),
                "close": str(b.c),
                "volume": str(b.v),
                "sma20": s20,
                "sma50": s50,
            }
            for b, s20, s50 in zip(bars, sma20, sma50, strict=True)
        ],
        "markers": markers,
        "watches": store.list_kline_watches(status="ACTIVE", symbol=sym),
        "position": _position_overlay(sym, store, cfg, now_utc),
    }


def _snapshot_holdings(store: store_mod.DeskStore) -> tuple[dict[str, Decimal] | None, str | None]:
    """Stock quantities by symbol from the latest stored holdings snapshot, and its taken_utc.

    Read-only (never fetches). (None, None) when there is no usable snapshot: one saved while the Gateway was
    down has no positions, so only a connected snapshot is compared with the fills."""
    snap = store.latest_holdings_snapshot()
    if not snap or not str(snap.get("connection_status") or "").startswith("CONNECTED"):
        return None, None
    qty: dict[str, Decimal] = {}
    try:
        for p in snap.get("positions") or []:
            sym = str(p.get("symbol") or "").upper()
            if not sym or p.get("sec_type") not in (None, "", "STK"):
                continue
            qty[sym] = qty.get(sym, Decimal(0)) + _dec(p.get("quantity") or 0)
    except ArithmeticError:
        return None, None
    return qty, snap.get("taken_utc")


LEDGER_NAMES = (
    ledger_mod.OBSERVED_STRATEGY_LEDGER,
    ledger_mod.BROKER_PAPER_LEDGER,
    ledger_mod.COUNTERFACTUAL_LEDGER,
)
_FIGURE_MONEY_KEYS = (
    "gross_trading_pnl",
    "observed_net_trading_pnl",
    "estimated_net_trading_pnl",
    "reported_commission",
    "estimated_commission",
)


def _ledger_param(query: dict[str, list[str]]) -> str | None:
    """The ?ledger= value: blank or absent -> OBSERVED_STRATEGY_LEDGER (the default); an unknown name -> None."""
    raw = str((query.get("ledger") or [""])[0] or "").strip().upper()
    if not raw:
        return ledger_mod.DEFAULT_LEDGER
    return raw if raw in LEDGER_NAMES else None


def _commission_model(cfg: dict) -> commission_mod.EstimateModel | None:
    """The [profitability] commission estimate (an ASSUMPTION); None when unset or invalid (estimated figures then
    stay None whenever a fill's commission is UNAVAILABLE)."""
    prof = cfg.get("profitability") or {}
    per_share = prof.get("commission_estimate_per_share")
    per_order_min = prof.get("commission_estimate_per_order_min")
    if per_share is None or per_order_min is None:
        return None
    try:
        return commission_mod.EstimateModel.from_config(per_share, per_order_min)
    except ValueError:
        return None


def _build_ledger(store: store_mod.DeskStore, cfg: dict, name: str) -> dict:
    """One ledger from UNFILTERED store rows (every fill revision, every order, every downtime_exits row).
    release_guard is applied afterwards, only to what is shown. downtime_exits (and so trades.apply_backfill, inside
    ledger.build_counterfactual_ledger) is read for the COUNTERFACTUAL_LEDGER only."""
    model = _commission_model(cfg)
    fills = store.list_fills_raw()
    if name == ledger_mod.BROKER_PAPER_LEDGER:
        return ledger_mod.build_broker_ledger(fills, model=model)
    orders = store.list_orders(limit=-1)  # SQLite LIMIT -1: every order (a capped list would drop old fills' orders)
    if name == ledger_mod.OBSERVED_STRATEGY_LEDGER:
        return ledger_mod.build_observed_ledger(orders, fills, model=model)
    if name == ledger_mod.COUNTERFACTUAL_LEDGER:
        return ledger_mod.build_counterfactual_ledger(orders, fills, store.list_downtime_exits(), model=model)
    raise ValueError(f"unknown ledger {name!r}")


def _figures_view(fig: dict, name: str) -> dict:
    """The three P&L figures (and commission statuses) of one trade or total, money as 0.01 strings (None stays
    None: an unknown figure is never shown as zero)."""
    out: dict = {"ledger": name}
    for key in _FIGURE_MONEY_KEYS:
        out[key] = trades_mod._q2n(fig.get(key))
    out["commission_status"] = fig.get("commission_status")
    out["estimated_commission_status"] = fig.get("estimated_commission_status")
    out["unavailable_fill_count"] = fig.get("unavailable_fill_count")
    out["fill_count"] = fig.get("fill_count")
    return out


def _excluded_counts(rows: list[dict]) -> dict[str, int]:
    """Ledger exclusions as counts by reason only (the rows can carry order refs of release-guarded symbols)."""
    out: dict[str, int] = {}
    for r in rows:
        key = str(r.get("reason") or "UNKNOWN")
        out[key] = out.get(key, 0) + 1
    return out


def _trades_context(
    store: store_mod.DeskStore,
    market_data: MarketDataService,
    now_utc: dt.datetime,
    cfg: dict | None = None,
    ledger_name: str = ledger_mod.DEFAULT_LEDGER,
) -> dict:
    """Trades, daily series and summary of ONE ledger (default OBSERVED_STRATEGY_LEDGER: real fills of the desk's own
    live orders, no simulated rows). Read-only: no writes, no broker.

    The ledger is built from unfiltered store rows; release_guard then hides excluded symbols from what is shown, and
    the totals say so (release_guard.hidden_trade_count > 0 -> totals cover the visible rows only, not the ledger).
    Simulated downtime exits appear only in the COUNTERFACTUAL_LEDGER, each labelled.
    """
    led = _build_ledger(store, cfg if cfg is not None else {}, ledger_name)
    visible_fills = [f for f in led["fills"] if not release_guard.is_excluded(str(f.get("symbol") or ""))]
    hidden_fills = len(led["fills"]) - len(visible_fills)
    visible_entries = [e for e in led["entries"] if not release_guard.is_excluded(str(e.get("symbol") or ""))]
    hidden_trades = len(led["entries"]) - len(visible_entries)
    fills, bad_times = trades_mod.split_fills(visible_fills)
    if ledger_name == ledger_mod.COUNTERFACTUAL_LEDGER:
        holdings, holdings_utc = None, None  # simulated exits change the quantity: no broker-snapshot comparison
    else:
        holdings, holdings_utc = _snapshot_holdings(store)
    today = trades_mod.today_session(now_utc)
    first = trades_mod.build_trades(fills, {})
    marks = {
        sym: _position_mark(sym, store, market_data, now_utc)
        for sym in {t["symbol"] for t in first if t["status"] == "OPEN"}
    }
    rows = trades_mod.build_trades(fills, marks, holdings=holdings, holdings_utc=holdings_utc)
    by_id = {e["trade_id"]: e for e in visible_entries}
    for row in rows:
        entry = by_id.get(row["trade_id"])
        if entry is None:  # cannot happen (same fills, same pairing); never invent figures
            row.update(_figures_view({}, ledger_name))
            continue
        row.update(_figures_view(entry, ledger_name))
        row["gross_basis"] = entry["gross_basis"]
        row["simulated"] = bool(entry["simulated"])
        if entry["simulated"]:
            row["simulated_label"] = ledger_mod.SIMULATED_LABEL
            row["fills"] = [
                {
                    "fill_id": fl.get("fill_id"),
                    "action": fl.get("action"),
                    "filled_qty": fl.get("filled_qty"),
                    "fill_price": fl.get("fill_price"),
                    "fill_utc": fl.get("fill_utc"),
                    "simulated": bool(fl.get("simulated")),
                    "label": fl.get("label") if fl.get("simulated") else None,
                    "commission_status": fl.get("commission_status"),
                }
                for fl in entry["fills"]
            ]
    counted = [e for e in visible_entries if e["status"] != "INCOMPLETE"]
    totals = _figures_view(commission_mod.sum_figures(counted), ledger_name)
    totals.update(
        trade_count=len(visible_entries),
        trades_in_totals=len(counted),
        incomplete_count=len(visible_entries) - len(counted),
        scope="LEDGER" if hidden_trades == 0 else "VISIBLE_ROWS_ONLY",
        complete=hidden_trades == 0,
        release_guard_hidden_trade_count=hidden_trades,
        commission_model=led.get("commission_model"),
        gross_basis="OPEN trades count their realized part only",
    )
    # A downtime backfill still RUNNING may yet record a simulated exit for a held position: flag the open trades
    # that were opened before that gap ended, so the UI shows them as being backfilled rather than plainly held.
    running_ends = [g.get("gap_end_utc") for g in store.list_downtime_outages(("RUNNING",))]
    for t in rows:
        if t["status"] == "OPEN" and any(_opened_by(t["opened_utc"], end) for end in running_ends):
            t["backfill_running"] = True
    guard = {
        "hidden_trade_count": hidden_trades,
        "hidden_fill_count": hidden_fills,
        "totals_scope": totals["scope"],
        "note": (
            "release_guard 隱藏了部分交易；以下合計只涵蓋可顯示的交易，不是此帳本的完整合計"
            if hidden_trades
            else None
        ),
    }
    closes: dict[str, dict[str, Decimal]] = {}
    for sym in {str(f["symbol"]) for f in fills}:
        closes[sym] = {b.d.isoformat(): b.c for b in market_data.get_daily_bars(sym)}
    nlv_rows = store.list_daily_pnl(limit=365)
    days = trades_mod.day_series(fills, closes, today, marks, nlv_rows)
    baseline = None
    dated = [r for r in nlv_rows if r.get("trade_date") and r.get("nlv_usd") is not None]
    if dated:
        baseline = Decimal(str(min(dated, key=lambda r: r["trade_date"])["nlv_usd"]))
    summary = trades_mod.summarize(
        rows, days, today, baseline_nlv=baseline, extra_reasons=[trades_mod.BAD_FILL_TIME] if bad_times else []
    )
    summary.update(
        ledger=ledger_name,
        includes_backfill=any(e["simulated"] for e in visible_entries),
        scope=totals["scope"],
        release_guard_hidden_trade_count=hidden_trades,
        gross_trading_pnl=totals["gross_trading_pnl"],
        observed_net_trading_pnl=totals["observed_net_trading_pnl"],
        estimated_net_trading_pnl=totals["estimated_net_trading_pnl"],
        commission_status=totals["commission_status"],
        estimated_commission_status=totals["estimated_commission_status"],
    )
    for d in days:
        d["ledger"] = ledger_name
        d["gross_of_commission"] = True  # day rows are mark-to-market gross; no per-day net figure is computed
    return {
        "ledger": ledger_name,
        "trades": rows,
        "days": days,
        "summary": summary,
        "ledger_totals": totals,
        "release_guard": guard,
        "excluded_counts": _excluded_counts(led.get("excluded") or []),
    }


def _ledger_meta(name: str) -> dict:
    return {
        "ledger": name,
        "ledger_default": name == ledger_mod.DEFAULT_LEDGER,
        "counterfactual": name == ledger_mod.COUNTERFACTUAL_LEDGER,
        "ledgers_available": list(LEDGER_NAMES),
    }


def _reconciliation_view(store: store_mod.DeskStore) -> dict:
    """Read-only reconciliation state: the RECONCILIATION_REQUIRED lock, the latest reconcile run (coverage,
    watermark, result) and the execution coverage. Mismatch details are summarized as counts by kind."""
    try:
        lock = store.get_reconciliation_lock()
    except Exception:
        lock = {"active": True, "reasons": ["UNREADABLE_LOCK_VALUE"]}  # same fail-closed reading as the store
    lock_view = {"active": False}
    if lock is not None:
        lock_view = {
            "active": True,
            "reasons": [str(r) for r in (lock.get("reasons") or [])],
            "since_utc": lock.get("since_utc"),
            "updated_utc": lock.get("updated_utc"),
            "run_id": lock.get("run_id"),
        }
    runs = store.list_reconcile_runs(limit=1)
    latest = None
    if runs:
        r = runs[0]
        mismatches = (r.get("details") or {}).get("mismatches") or []
        kinds: dict[str, int] = {}
        for m in mismatches:
            k = str((m or {}).get("kind") or "UNKNOWN") if isinstance(m, dict) else "UNKNOWN"
            kinds[k] = kinds.get(k, 0) + 1
        latest = {
            "run_id": r.get("run_id"),
            "started_utc": r.get("started_utc"),
            "completed_utc": r.get("completed_utc"),
            "lease_generation": r.get("lease_generation"),
            "result": r.get("result"),
            "coverage": {
                "open_orders": r.get("open_orders_ok"),
                "executions": r.get("executions_ok"),
                "positions": r.get("positions_ok"),
                "full": r.get("full_coverage"),
            },
            "execution_watermark_utc": r.get("execution_watermark_utc"),
            "mismatch_kinds": kinds,
        }
    return {
        "reconciliation_required": lock_view["active"],
        "lock": lock_view,
        "latest_run": latest,
        "execution_coverage": store.get_execution_coverage(),
        "incomplete_run_streak": store.incomplete_reconcile_streak(),
    }


def _opened_by(opened_utc: object, gap_end_utc: object) -> bool:
    """True if the trade opened at or before the gap end; an unreadable time counts as True (flag, never hide)."""
    try:
        return settings.parse_utc(str(opened_utc)) <= settings.parse_utc(str(gap_end_utc))
    except Exception:
        return True


_TRADE_PAD = {"5m": dt.timedelta(minutes=30), "1h": dt.timedelta(hours=6), "1d": dt.timedelta(days=3)}


def _trade_bars(trade: dict, store: store_mod.DeskStore, market_data: MarketDataService, now_utc: dt.datetime) -> dict:
    """Bars around one trade, from caches only (never a fetcher). Intraday bars are read straight from mtf_bars up to
    the cutoff, forming bar included, as before the downtime backfill branch: the replay cut (closed bars only) belongs
    to research as of a past moment, not to this live chart (ruling R30 M2)."""
    sym = trade["symbol"]
    opened = settings.parse_utc(trade["opened_utc"])
    end_trade = settings.parse_utc(trade["closed_utc"]) if trade["closed_utc"] else now_utc
    span = end_trade - opened
    tf = "5m" if span <= dt.timedelta(days=2) else ("1h" if span <= dt.timedelta(days=20) else "1d")
    pad = max(span * 0.15, _TRADE_PAD[tf])
    start, end = opened - pad, end_trade + pad
    out_bars: list[dict] = []
    timezone = "America/New_York"
    if tf == "1d":
        lo, hi = start.astimezone(settings.NY).date(), end.astimezone(settings.NY).date()
        daily = market_data.get_daily_bars(sym)
        closes = [b.c for b in daily]
        sma20 = _sma_series(closes, 20)
        sma50 = _sma_series(closes, 50)
        for b, s20, s50 in zip(daily, sma20, sma50, strict=True):
            if lo <= b.d <= hi:
                out_bars.append(
                    {
                        "time": b.d.isoformat(),
                        "open": str(b.o),
                        "high": str(b.h),
                        "low": str(b.lo),
                        "close": str(b.c),
                        "volume": str(b.v),
                        "sma20": s20,
                        "sma50": s50,
                    }
                )
    else:
        cutoff = min(end, now_utc)
        sym = release_guard.assert_allowed(sym, context="api._trade_bars")
        cached = store.get_mtf_bars(sym, tf, as_of_utc=cutoff, limit=3000)
        sma20 = mtf.sma_series([_dec(b["close"]) for b in cached], 20)
        vwap = mtf.vwap_series(cached) if tf == "5m" else [None] * len(cached)
        for b, s20, vw in zip(cached, sma20, vwap, strict=True):
            if start <= settings.parse_utc(b["bar_utc"]) <= end:
                out_bars.append(
                    {
                        "time": b["bar_utc"],
                        "open": b["open"],
                        "high": b["high"],
                        "low": b["low"],
                        "close": b["close"],
                        "volume": b["volume"],
                        "sma20": s20,
                        "vwap": vw,
                    }
                )
    return {"bars": out_bars, "timeframe": tf, "timezone": timezone}


def _position_overlay(sym: str, store: store_mod.DeskStore, cfg: dict, now_utc: dt.datetime) -> dict | None:
    """Held quantity and exit-plan levels for the K-line chart, from the latest stored holdings snapshot.

    Read-only: no quote call from the API (the chart already shows the latest bar) and no watermark writes."""
    snap = store.latest_holdings_snapshot() or {}
    for p in snap.get("positions") or []:
        if str(p.get("symbol") or "").upper() != sym:
            continue
        try:
            if Decimal(str(p.get("quantity") or 0)) <= 0:
                return None
            plan = exits.position_plan(symbol=sym, avg_cost=p.get("avg_cost"), store=store, cfg=cfg, now_utc=now_utc)
        except Exception:
            return None
        # plan_source: "update" when an accepted plan update applies (position_plan then also carries plan_update), else "entry"
        return {
            **plan,
            "plan_source": plan.get("plan_source") or exits.PLAN_SOURCE_ENTRY,
            "quantity": str(p.get("quantity")),
            "snapshot_utc": snap.get("taken_utc"),
        }
    return None


def _open_trade_effective_stop(
    sym: str, cost: Decimal, store: store_mod.DeskStore, cfg: dict, default_stop: float, inverse_cap: int, stop_pct: float, stop_source: str
) -> tuple[float, str]:
    """(stop_pct, source) of an OPEN trade as the exit monitor applies it: exits.effective_plan over the live entry
    (exits._latest_entry_for_symbol) and the latest snapshot's avg_cost (else the trade's cost), like _position_overlay.
    Read-only; when it cannot be read the entry-based values are returned unchanged."""
    try:
        etf = {e.symbol: e for e in (cfg or {}).get("etfs") or []}.get(sym)
        snap = store.latest_holdings_snapshot() or {}
        pos = next(
            (p for p in snap.get("positions") or [] if str(p.get("symbol") or "").upper() == sym and p.get("sec_type") in (None, "", "STK")),
            None,
        )
        avg_cost = (pos or {}).get("avg_cost") or cost
        eff = exits.effective_plan(
            store=store,
            symbol=sym,
            entry=exits._latest_entry_for_symbol(store, sym),
            avg_cost=avg_cost,
            default_stop=default_stop,
            side=etf.side if etf else "",
            inverse_cap_days=inverse_cap,
        )
        return float(eff["stop_pct"]), str(eff["stop_source"])
    except Exception:  # noqa: BLE001 - a read-only view never fails on the plan overlay
        return stop_pct, stop_source


def _trade_levels(trade: dict, store: store_mod.DeskStore, cfg: dict) -> dict:
    """Stop, take-profit and exit price levels of one trade, for the chart's horizontal lines. Read-only.

    Same rules as exits.position_plan: the entry decision's stop_pct (else default_trailing_stop_pct) and
    default_take_profit_pct, both on the trade's average cost. For an OPEN trade the stop is the EFFECTIVE stop the exit
    monitor uses (exits.effective_plan: the live entry overlaid by an accepted plan update, source "update"), so the
    chart's stop line matches the monitor. Exits are the SELL legs as filled (or simulated)."""
    sym = str(trade.get("symbol") or "").upper()
    legs = trade.get("legs") or []
    entry_leg = next((leg for leg in legs if leg.get("action") == "BUY"), None)
    rid = entry_leg.get("research_id") if entry_leg else None
    out: dict = {
        "basis_price": None,
        "entry_research_id": rid,
        "stop": None,
        "take_profit": None,
        "exits": [
            {
                "price": leg.get("price"),
                "time_utc": leg.get("first_fill_utc"),
                "qty": leg.get("qty"),
                "simulated": bool(leg.get("simulated")),
                "order_ref": leg.get("order_ref"),
                "research_id": leg.get("research_id"),
            }
            for leg in legs
            if leg.get("action") == "SELL" and leg.get("price") is not None
        ],
    }
    try:
        cost = Decimal(str(trade.get("avg_cost") or trade.get("avg_entry") or "0"))
        entry = None
        detail = store.get_research_detail(rid) if rid else None
        for dec in (detail or {}).get("decisions") or []:
            if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                entry = {"stop_pct": float(dec.get("stop_pct") or 0)}
                break
        default_stop, take_profit_pct, inverse_cap = exits._exit_params(cfg)
        stop_pct = exits._effective_stop_pct(entry, default_stop)
        stop_source = "decision" if (entry and entry.get("stop_pct")) else "default"
    except (ArithmeticError, TypeError, ValueError):
        return out
    if str(trade.get("status") or "").upper() == "OPEN":
        stop_pct, stop_source = _open_trade_effective_stop(sym, cost, store, cfg, default_stop, inverse_cap, stop_pct, stop_source)
    if not cost.is_finite() or cost <= 0:
        return out
    cent = Decimal("0.01")
    out["basis_price"] = str(cost)
    if stop_pct > 0:
        out["stop"] = {
            "price": str((cost * (Decimal(1) - Decimal(str(stop_pct)) / Decimal(100))).quantize(cent)),
            "pct": stop_pct,
            "source": stop_source,
        }
    if take_profit_pct > 0:
        out["take_profit"] = {
            "price": str((cost * (Decimal(1) + Decimal(str(take_profit_pct)) / Decimal(100))).quantize(cent)),
            "pct": take_profit_pct,
            "source": "default",
        }
    return out


def _watch_view(w: dict, now_utc: dt.datetime) -> dict:
    """A kline_watches row plus effective_status: an ACTIVE row past its expiry reads EXPIRED. Never writes
    (the stored status is flipped by the worker and by GET /api/desk/watches)."""
    status = str(w.get("status") or "")
    if status == "ACTIVE":
        try:
            if settings.parse_utc(w["expires_utc"]) <= now_utc:
                status = "EXPIRED"
        except Exception:
            pass
    return {**w, "effective_status": status}


def _research_watches(detail: dict, store: store_mod.DeskStore, now_utc: dt.datetime) -> list[dict]:
    """AI K-line watches this research run set or cancelled (from its tool calls), still names as its source, or
    was triggered by, each with the watch's current row. Read-only."""
    rid = str(detail.get("research_id") or "")
    refs: dict[str, dict] = {}

    def add(wid: object, relation: str, step: object = None, tool_status: object = None) -> None:
        key = str(wid or "").strip()
        if key and key not in refs:
            refs[key] = {"watch_id": key, "relation": relation, "step": step, "tool_status": tool_status}

    ev = detail.get("event") or {}
    if ev.get("event_type") == "KLINE_WATCH":
        add((ev.get("payload") or {}).get("watch_id"), "TRIGGERED_THIS")
    for tc in detail.get("tool_calls") or []:
        snap = tc.get("result_snapshot") if isinstance(tc.get("result_snapshot"), dict) else {}
        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
        if tc.get("tool_name") == "set_kline_watch":
            add(snap.get("watch_id"), "SET", tc.get("step"), tc.get("status"))
        elif tc.get("tool_name") == "cancel_kline_watch":
            add(args.get("watch_id") or snap.get("watch_id"), "CANCEL", tc.get("step"), tc.get("status"))
    rows = {str(w["watch_id"]): w for w in store.list_kline_watches(limit=5000)}
    for wid, w in rows.items():
        if rid and w.get("source_research_id") == rid:
            add(wid, "SET")
    return [
        {**ref, "found": wid in rows, **(_watch_view(rows[wid], now_utc) if wid in rows else {})}
        for wid, ref in refs.items()
    ]


def _chart_overlays(sym: str, store: store_mod.DeskStore, cfg: dict, md: MarketDataService, now_utc: dt.datetime) -> dict:
    """Trade levels and AI K-line watches (every status) of one symbol, for the K-line tab. Read-only."""
    trades = [t for t in _trades_context(store, md, now_utc, cfg)["trades"] if t["symbol"] == sym]
    return {
        "symbol": sym,
        "checked_utc": now_utc.isoformat(timespec="seconds"),
        "trades": [
            {
                "trade_id": t["trade_id"],
                "status": t["status"],
                "opened_utc": t["opened_utc"],
                "closed_utc": t["closed_utc"],
                "levels": _trade_levels(t, store, cfg),
            }
            for t in trades[:20]
        ],
        "watches": [_watch_view(w, now_utc) for w in store.list_kline_watches(symbol=sym, limit=100)],
    }



REDO_NO_BLOCK_STATUSES = ("HOLD_NO_ORDER", "DEFERRED")
REDO_MAX_TRIGGER_AGE_HOURS = 24  # counted from the ORIGINAL trigger, so redo chains cannot extend it


def _redo_info(detail: dict, store: store_mod.DeskStore, now_utc: dt.datetime) -> dict:
    """Whether the user may queue a fresh re-run of this research ("重新研究"). Read-only.

    Allowed only for a live run that ended in an error: the research itself failed, or a BUY/SELL proposal was
    blocked by the risk gate with no order created. The redo goes through the normal worker, AI and risk gate."""
    rid = str(detail.get("research_id") or "")
    existing = store.find_event_by_dedupe(store_mod.DeskStore.redo_dedupe_key(rid)) if rid else None
    info: dict = {"can_redo": False, "reason": "", "blocked_reason": "", "redo_event_id": None, "redo_event_status": None, "redo_research_id": None}
    if existing:
        info["redo_event_id"] = existing["event_id"]
        info["redo_event_status"] = existing["status"]
        latest = store.latest_research_for_event(existing["event_id"])
        info["redo_research_id"] = latest["research_id"] if latest else None
        info["reason"] = "已重新研究過一次；如再被擋，請從新的那筆研究重做"
        return info
    ev = detail.get("event")
    if detail.get("is_replay") or detail.get("is_backfill") or not ev or ev.get("replay_mode"):
        info["reason"] = "歷史回放或補登紀錄不可重新研究"
        return info
    status = str(detail.get("status") or "")
    if status == "RUNNING":
        info["reason"] = "研究仍在執行"
        return info
    if detail.get("orders"):
        info["reason"] = "此研究已建立委託，不可重做（避免重複下單）"
        return info
    syms = {str(s).upper() for s in (ev.get("symbols") or [])}
    syms |= {str(d.get("symbol") or "").upper() for d in (detail.get("decisions") or [])}
    if any(release_guard.is_excluded(s) for s in syms if s):
        info["reason"] = "含受釋出日規則排除的標的"
        return info
    blocked = ""
    if status not in ("OK", "INSUFFICIENT_DATA", "STALE_DATA"):
        blocked = "; ".join(str(e) for e in (detail.get("errors") or [])) or f"research status {status}"
    else:
        for rk in detail.get("risk_checks") or []:
            if not rk.get("approved") and rk.get("decision_status") not in REDO_NO_BLOCK_STATUSES:
                blocked = "; ".join(str(x) for x in (rk.get("reasons") or [])) or str(rk.get("decision_status"))
                break
    if not blocked:
        info["reason"] = "此研究沒有被錯誤或風控攔截"
        return info
    info["blocked_reason"] = blocked
    orig_s = (ev.get("payload") or {}).get("original_received_utc") or ev.get("received_utc")
    try:
        orig_utc = settings.parse_utc(orig_s)
    except Exception:
        orig_utc = None
    if orig_utc is None or now_utc - orig_utc > dt.timedelta(hours=REDO_MAX_TRIGGER_AGE_HOURS):
        info["reason"] = f"原觸發已超過 {REDO_MAX_TRIGGER_AGE_HOURS} 小時，不可重新研究"
        return info
    snap = store.latest_holdings_snapshot()
    if not snap or not str(snap.get("connection_status") or "").startswith("CONNECTED"):
        info["reason"] = "IBKR paper 尚未連線；請先啟動並登入 IB Gateway"
        return info
    info["can_redo"] = True
    return info


def handle_request(
    *,
    method: str,
    path: str,
    query: dict[str, list[str]],
    body: dict | None,
    store: store_mod.DeskStore,
    cfg: dict,
    market_data: MarketDataService | None = None,
    executor: ibkr.PaperExecutor | None = None,
    clock=settings.utcnow,
    kill_switch_path: Path | None = None,
    baseline_path: Path | None = None,
) -> tuple[int, dict]:
    """Pure request router for /api/desk/* endpoints."""
    md = market_data or MarketDataService(store=store)
    now_utc = clock()
    k_path = kill_switch_path or ibkr.KILL_SWITCH
    b_path = baseline_path or ibkr.BASELINE

    if method == "GET" and path == "/api/desk/health":
        return 200, {"status": "ok", "checked_utc": now_utc.isoformat(timespec="seconds")}

    if method == "GET" and path == "/api/desk/status":
        return 200, status_view.build_status(store, cfg, now_utc)

    if method == "GET" and path == "/api/desk/triggers":
        return 200, status_view.build_triggers(store, cfg, md, now_utc)

    if method == "GET" and path == "/api/desk/overview":
        force_refresh = (query.get("refresh") or ["0"])[0] == "1"
        return 200, _build_overview(
            store, cfg, md, now_utc, k_path, b_path, executor=executor, force_refresh=force_refresh
        )

    if method == "GET" and path == "/api/desk/universe":
        return 200, _build_universe(store, cfg, md)

    if method == "GET" and path == "/api/desk/regime":
        refresh_macro = (query.get("refresh") or ["0"])[0] == "1"
        snap = store.get_macro_snapshot_pit()
        if (snap is None or refresh_macro) and cfg.get("macro", {}).get("enabled", True):
            try:
                snap = macro.fetch_macro_snapshot(cfg, now_utc=now_utc)
                store.save_macro_snapshot(snap)
            except Exception:
                pass
        as_of_d = now_utc.astimezone(settings.NY).date()
        diag = analytics.universe_diagnostics(md, cfg, as_of_date=as_of_d)
        sector_rs = market_intel.compute_sector_relative_strength(md, cfg, as_of_date=as_of_d)
        if cfg.get("intel", {}).get("cot_enabled", True) and md.daily_bars_override is None:
            cftc_cot = market_intel.fetch_cftc_cot(as_of_date=as_of_d, cfg=cfg, force_refresh=refresh_macro)
        else:
            cftc_cot = {"available": False, "gold": None, "silver": None}
        rss_feeds = [f["name"] for f in cfg.get("news", {}).get("rss", [])]
        massive_tickers = list(cfg.get("news", {}).get("massive_tickers", []))
        cal_payload = macro_calendar.upcoming_events(now_utc, cfg=cfg)
        icfg = cfg.get("intel", {})
        return 200, release_guard.scrub({
            "checked_utc": now_utc.isoformat(timespec="seconds"),
            "macro": snap or {"regime": "UNKNOWN", "guidance": "尚未取得總經快照", "benchmarks": {}},
            "calendar": cal_payload,
            "sector_rs": sector_rs,
            "cftc_cot": cftc_cot,
            "data_sources": {
                "rss_count": len(rss_feeds),
                "rss_feeds": rss_feeds,
                "massive_tickers": massive_tickers,
                "macro_symbols": list(cfg.get("macro", {}).get("symbols", [])),
                "sec_edgar_8k_enabled": bool(cfg.get("news", {}).get("sec_edgar", {}).get("enabled", True)),
                "fred_enabled": bool(cfg.get("macro", {}).get("fred_enabled", True)),
                "extended_hours_enabled": bool(icfg.get("extended_hours_enabled", True)),
                "options_enabled": bool(icfg.get("options_enabled", True)),
                "cot_enabled": bool(icfg.get("cot_enabled", True)),
                "finnhub_configured": bool(settings.finnhub_key()),
                "fred_key_configured": bool(settings.fred_key()),
                "massive_configured": bool(settings.massive_key()),
                "alpaca_configured": settings.alpaca_configured(),
                "quote_fallback": str(cfg.get("intraday", {}).get("quote_fallback") or ""),
            },
            "llm": llm.active_provider_info(cfg),
            "diagnostics": diag,
        })

    if method == "GET" and path == "/api/desk/daily-pnl":
        store.backfill_daily_pnl_from_snapshots()
        lim_raw = (query.get("limit") or ["90"])[0]
        limit = max(1, min(365, int(lim_raw))) if lim_raw.isdigit() else 90
        items = store.list_daily_pnl(limit=limit)
        return 200, {
            "count": len(items),
            "latest": items[0] if items else None,
            "items": items,
            "figure_source": "BROKER_ACCOUNT_NLV_SNAPSHOT",  # account NetLiquidation change, not a trade ledger
        }

    if method == "GET" and path == "/api/desk/exit-incidents":
        return 200, _exit_incidents_view(store, cfg, now_utc)

    if method == "GET" and path == "/api/desk/reconciliation":
        return 200, release_guard.scrub({"checked_utc": now_utc.isoformat(timespec="seconds"), **_reconciliation_view(store)})

    if method == "GET" and path == "/api/desk/decisions":
        q_first = lambda k: (query.get(k) or [None])[0]  # noqa: E731
        limit_raw = q_first("limit")
        limit = max(1, min(500, int(limit_raw))) if (limit_raw and limit_raw.isdigit()) else 100
        items = store.list_decisions(
            date=q_first("date"),
            tz=settings.TAIPEI if q_first("tz") == "taipei" else None,
            symbol=q_first("symbol"),
            trigger_type=q_first("trigger_type"),
            trigger_source=q_first("trigger_source"),
            outcome=q_first("outcome"),
            limit=limit,
        )
        return 200, {"count": len(items), "items": items}

    if method == "POST" and path.startswith("/api/desk/decisions/") and path.endswith("/redo"):
        rid = urllib.parse.unquote(path.removeprefix("/api/desk/decisions/").removesuffix("/redo")).strip("/")
        detail = store.get_research_detail(rid) if rid else None
        if detail is None:
            return 404, {"detail": "decision not found"}
        info = _redo_info(detail, store, now_utc)
        if info["redo_event_id"]:
            return 200, {"research_id": rid, "event_id": info["redo_event_id"], "inserted": False, "redo": info}
        if not info["can_redo"]:
            return 409, {"detail": info["reason"], "redo": info}
        sess = calendar.session_info(now_utc)["session"]
        inserted, ev_id = store.enqueue_redo_event(
            original_event=detail["event"],
            research_id=rid,
            blocked_reason=info["blocked_reason"],
            now_utc=now_utc,
            market_session=sess,
        )
        return 201 if inserted else 200, {"research_id": rid, "event_id": ev_id, "inserted": inserted}

    if method == "GET" and path.startswith("/api/desk/decisions/"):
        rid = urllib.parse.unquote(path.removeprefix("/api/desk/decisions/")).strip("/")
        detail = store.get_research_detail(rid)
        if detail is None:
            return 404, {"detail": "decision not found"}
        return 200, {
            **detail,
            "redo": _redo_info(detail, store, now_utc),
            "kline_watches": _research_watches(detail, store, now_utc),
        }

    if method == "GET" and path == "/api/desk/chart":
        q_first = lambda k, default="": (query.get(k) or [default])[0]  # noqa: E731
        etfs = cfg.get("etfs") or []
        default_sym = etfs[0].symbol if etfs else ""
        sym = q_first("symbol", default_sym)
        if not sym or release_guard.is_excluded(sym):
            return 404, {"detail": f"unknown symbol {sym}"}
        tf = q_first("timeframe", "1d").lower()
        if tf not in ("1d", "1h", "5m", "1m"):
            return 422, {"detail": "timeframe must be 1d, 1h, 5m, or 1m"}
        lim_raw = q_first("limit", "120")
        limit = max(10, min(1000, int(lim_raw))) if lim_raw.isdigit() else 120
        res = _build_chart(sym, tf, limit, store, cfg, md, now_utc)
        if "_status" in res:
            code = res.pop("_status")
            return code, {"detail": res.get("error", "error")}
        return 200, res

    if method == "GET" and path == "/api/desk/chart/overlays":
        sym = ((query.get("symbol") or [""])[0] or "").strip().upper()
        if not sym or release_guard.is_excluded(sym) or sym not in {e.symbol for e in (cfg.get("etfs") or [])}:
            return 404, {"detail": f"unknown symbol {sym}"}
        return 200, release_guard.scrub(_chart_overlays(sym, store, cfg, md, now_utc))

    if method == "GET" and path == "/api/desk/mtf":
        etfs = cfg.get("etfs") or []
        universe = {e.symbol for e in etfs}
        sym = ((query.get("symbol") or [""])[0] or "").upper()
        if sym:
            if release_guard.is_excluded(sym) or sym not in universe:
                return 404, {"detail": f"unknown symbol {sym}"}
            return 200, _compute_mtf_for_symbol(sym, store, cfg, md, now_utc)
        items = [_compute_mtf_for_symbol(e.symbol, store, cfg, md, now_utc) for e in etfs]
        return 200, {
            "checked_utc": now_utc.isoformat(timespec="seconds"),
            "count": len(items),
            "items": items,
        }

    if method == "GET" and path == "/api/desk/intel":
        universe = {e.symbol for e in (cfg.get("etfs") or [])}
        sym = ((query.get("symbol") or [""])[0] or "").upper()
        if not sym or release_guard.is_excluded(sym) or sym not in universe:
            return 404, {"detail": f"unknown symbol {sym!r}"}
        return 200, {
            "checked_utc": now_utc.isoformat(timespec="seconds"),
            "symbol": sym,
            "quote": md.get_quote(sym, now_utc, is_replay=False).to_dict(),
            "extended": market_intel.fetch_extended_session_move(
                sym, cfg=cfg, as_of_utc=now_utc, is_replay=False, market_data=md
            ),
            "options": market_intel.fetch_options_sentiment(
                sym, cfg=cfg, as_of_utc=now_utc, is_replay=False, market_data=md
            ),
        }

    if method == "GET" and path == "/api/desk/watches":
        store.expire_kline_watches(now_utc)
        st = ((query.get("status") or [""])[0] or "").strip().upper() or None
        sym = ((query.get("symbol") or [""])[0] or "").strip().upper() or None
        if sym and release_guard.is_excluded(sym):
            return 404, {"detail": f"excluded symbol {sym}"}
        items = store.list_kline_watches(status=st, symbol=sym, limit=100)
        return 200, {"count": len(items), "items": items}

    if method == "POST" and path.startswith("/api/desk/watches/") and path.endswith("/cancel"):
        wid = urllib.parse.unquote(path.removeprefix("/api/desk/watches/").removesuffix("/cancel")).strip("/")
        if not wid:
            return 404, {"detail": "watch not found"}
        cancelled = store.cancel_kline_watch(wid, now_utc=now_utc)
        return 200, {"watch_id": wid, "cancelled": cancelled}

    if method == "POST" and path == "/api/desk/events/news":
        if not isinstance(body, dict):
            return 422, {"detail": "JSON object body required"}
        try:
            item = news.normalize_push_news(body, now_utc)
        except ValueError as exc:
            return 422, {"detail": str(exc)}
        mapped, reasons = taxonomy.match_news(item, cfg)
        sess = calendar.session_info(now_utc)["session"]
        max_age_h = float(cfg.get("news", {}).get("max_trigger_news_age_hours", 24))
        inserted, ev_id = store.ingest_news_item(
            item=item,
            mapped_etfs=mapped,
            match_reasons=reasons,
            now_utc=now_utc,
            market_session=sess,
            replay_mode=False,
            max_trigger_age_hours=max_age_h,
        )
        return 201 if inserted else 200, {
            "news_id": item["id"],
            "inserted": inserted,
            "mapped_etfs": mapped,
            "match_reasons": reasons,
            "event_id": ev_id,
        }

    if method == "GET" and path == "/api/desk/trades":
        ledger_name = _ledger_param(query)
        if ledger_name is None:
            return 422, {"detail": f"ledger must be one of {', '.join(LEDGER_NAMES)}"}
        lim_raw = (query.get("limit") or ["100"])[0]
        limit = max(1, min(500, int(lim_raw))) if lim_raw.isdigit() else 100
        ctx = _trades_context(store, md, now_utc, cfg, ledger_name)
        return 200, release_guard.scrub(
            {
                **_ledger_meta(ledger_name),
                "summary": ctx["summary"],
                "ledger_totals": ctx["ledger_totals"],
                "release_guard": ctx["release_guard"],
                "excluded_counts": ctx["excluded_counts"],
                "days": ctx["days"],
                "items": ctx["trades"][:limit],
            }
        )

    if method == "GET" and path.startswith("/api/desk/trades/"):
        tid = urllib.parse.unquote(path[len("/api/desk/trades/") :])
        if not trades_mod.TRADE_ID_RE.fullmatch(tid):
            return 404, {"detail": "trade not found"}
        ledger_name = _ledger_param(query)
        if ledger_name is None:
            return 422, {"detail": f"ledger must be one of {', '.join(LEDGER_NAMES)}"}
        ctx = _trades_context(store, md, now_utc, cfg, ledger_name)
        trade = next((t for t in ctx["trades"] if t["trade_id"] == tid), None)
        if trade is None:
            return 404, {"detail": "trade not found"}
        rids = [leg["research_id"] for leg in trade["legs"] if leg.get("research_id")]
        briefs = store.get_decision_briefs(rids, trade["symbol"])
        decisions = [
            {"research_id": rid, "found": True, **briefs[rid]} if rid in briefs else {"research_id": rid, "found": False}
            for rid in dict.fromkeys(rids)
        ]
        markers = [
            {
                "kind": "FILL_BUY" if leg["action"] == "BUY" else "FILL_SELL",
                "symbol": trade["symbol"],
                "time_utc": leg["first_fill_utc"],
                "action": leg["action"],
                "fill_price": leg["price"],
                "filled_qty": leg["qty"],
                "research_id": leg.get("research_id"),
                "order_ref": leg["order_ref"],
                "label": f"{leg['action']} {leg['qty']} @ {leg['price']}",
            }
            for leg in trade["legs"]
        ]
        for m, leg in zip(markers, trade["legs"], strict=True):
            if leg.get("simulated"):
                m["simulated"] = True
                m["label"] = f"{trades_mod.BACKFILL_LABEL} · {leg['action']} {leg['qty']} @ {leg['price']}"
        for piece in (trade.get("backfill") or {}).get("uncounted", []):
            markers.append(
                {
                    "kind": "FILL_SELL",
                    "counted": False,
                    "symbol": trade["symbol"],
                    "time_utc": piece["fill_utc"],
                    "action": "SELL",
                    "fill_price": piece["price"],
                    "filled_qty": piece["qty"],
                    "order_ref": piece["fill_id"],
                    "label": f"實際平倉 {piece['qty']} @ {piece['price']} · 不計入損益",
                }
            )
        chart = _trade_bars(trade, store, md, now_utc)
        reasons = [] if chart["bars"] else ["NO_CACHED_BARS"]
        return 200, release_guard.scrub(
            {
                **_ledger_meta(ledger_name),
                "trade": trade,
                "decisions": decisions,
                "markers": markers,
                "position": {"avg_cost": trade["avg_cost"]},
                "levels": _trade_levels(trade, store, cfg),
                **chart,
                "available": bool(chart["bars"]),
                "reasons": reasons,
            }
        )

    return 404, {"detail": "not found"}


_CLIENT_DISCONNECT_ERRORS = (BrokenPipeError, ConnectionAbortedError, ConnectionResetError)


def _write_json(handler: BaseHTTPRequestHandler, code: int, payload: dict) -> None:
    """Serialize and write a JSON HTTP response, ignoring expected client disconnects."""
    raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)
    except _CLIENT_DISCONNECT_ERRORS:
        return


class _DeskHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128  # the default 5 refuses connections when several desk pages load at once


def make_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8003,
    store: store_mod.DeskStore | None = None,
    cfg: dict | None = None,
) -> ThreadingHTTPServer:
    cfg = cfg or settings.load()
    db = store or store_mod.DeskStore(settings.DB_PATH)
    db.migrate_legacy_files(cfg)
    executor = ibkr.PaperExecutor(
        port=int(cfg.get("execution", {}).get("port", ibkr.PAPER_PORT)),
        expected_account=settings.configured_paper_account(cfg), bars_timeout_seconds=ibkr.bars_timeout_seconds(cfg),
    )
    allow_yf = bool(cfg.get("mtf", {}).get("allow_yfinance_fallback", True))
    fb_q, fb_1m, fb_tf = alpaca.make_fallbacks(cfg, yf_fallback=mtf.fetch_yf_bars if allow_yf else None)
    market_data = MarketDataService(
        store=db,
        quote_fetcher=executor.fetch_quote,
        intraday_fetcher=executor.fetch_intraday_bars,
        timeframe_fetcher=executor.fetch_timeframe_bars,
        fallback_timeframe_fetcher=fb_tf,
        fallback_quote_fetcher=fb_q,
        fallback_intraday_fetcher=fb_1m,
        fallback_cooldown_minutes=bars_cooldown_minutes(cfg),
    )
    market_data.nav_fetcher = executor.fetch_etf_nav  # read-only NAV ticks for the get_etf_nav research tool

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _valid_host(self) -> bool:
            h = (self.headers.get("Host") or "").split(":", 1)[0].lower()
            return h in ("127.0.0.1", "localhost", "")

        def _send_json(self, code: int, payload: dict) -> None:
            _write_json(self, code, payload)

        def do_GET(self):  # noqa: N802
            if not self._valid_host():
                self._send_json(400, {"detail": "invalid host"})
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                code, payload = handle_request(
                    method="GET",
                    path=parsed.path,
                    query=qs,
                    body=None,
                    store=db,
                    cfg=cfg,
                    market_data=market_data,
                    executor=executor,
                )
            except Exception:  # answer 500: a dropped connection looks to the page like "the API is not running"
                logger.exception("GET %s failed", parsed.path)
                code, payload = 500, {"detail": "internal error"}
            self._send_json(code, payload)

        def do_POST(self):  # noqa: N802
            if not self._valid_host():
                self._send_json(400, {"detail": "invalid host"})
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            length = int(self.headers.get("Content-Length") or 0)
            body = None
            if length > 0:
                try:
                    raw_body = self.rfile.read(length)
                except _CLIENT_DISCONNECT_ERRORS:
                    return
                try:
                    body = json.loads(raw_body.decode("utf-8"))
                except ValueError:
                    self._send_json(400, {"detail": "invalid JSON"})
                    return
            code, payload = handle_request(
                method="POST",
                path=parsed.path,
                query=qs,
                body=body,
                store=db,
                cfg=cfg,
                market_data=market_data,
                executor=executor,
            )
            self._send_json(code, payload)

    return _DeskHTTPServer((host, port), Handler)


def serve(host: str = "127.0.0.1", port: int = 8003) -> None:
    settings.load_local_env()
    srv = make_server(host=host, port=port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
