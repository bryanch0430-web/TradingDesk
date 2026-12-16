"""Single-machine event-driven background worker for desk.

Coordinates:
1. Fast RSS/Massive news polling + push ingestion -> taxonomy association -> SQLite events
2. Independent daily K-line alert scanning -> SQLite events
3. Event claiming -> AI tool-using research -> independent risk control -> IBKR paper auto-submit
4. Broker order & fill reconciliation
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import datetime as dt
import logging
import os
import sys
import threading
import time
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from event_desk import (
    agent,
    analytics,
    backfill,
    backfill_rules,
    backfill_state,
    calendar,
    data,
    exits,
    ibkr,
    kline,
    llm,
    macro,
    mtf,
    news,
    release_guard,
    risk,
    risk_review,
    settings,
    taxonomy,
    trades,
    watches,
)
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService, Quote

logger = logging.getLogger(__name__)

BACKFILL_CLOSE_SNAPSHOT_MAX_AGE_S = 120  # §5.13: a close order is never sized from an older or disconnected snapshot
BACKFILL_CLOSE_REASON = "BACKFILL_CLOSE"
BACKFILL_CLOSE_STUCK_GRACE_S = 60  # a close order still PENDING_SEND this long after creation never got a submit status
BACKFILL_CLOSE_MAX_AGE_SESSIONS = 5  # a simulated exit older than this many XNYS sessions is held back (check by hand)
BACKFILL_CLOSE_MAX_ORDERS_PER_PASS = ibkr.MAX_ORDERS_PER_RUN  # as the live path's per-run cap
BACKFILL_CLOSE_MAX_ATTEMPTS = 3  # R32: close orders per downtime exit row in all (the first one and up to two more)
# R34 / R38: the message ibkr reconcile adds when the desk's own cancel-after (intraday TTL) cancelled the order and
# IBKR confirmed it. Only such a CANCELLED close, or a REJECTED one that never reached IBKR, is followed by another.
BACKFILL_CLOSE_TTL_CANCEL_MSG = "intraday order expired and cancelled"
BACKFILL_CLOSE_LMT_STUCK_GRACE_S = 60  # R37: an active close limit this long past its cancel-after goes to reconcile
BACKFILL_CLOSE_MAX_QUOTES_PER_PASS = 2  # R40: quote fetches per close pass (they run under the executor lock)
BACKFILL_CLOSE_NO_LMT_BEFORE_CLOSE = dt.timedelta(minutes=5)  # R35: no backfill limit in the last 5 min of a session
HEARTBEAT_SNAPSHOT_MAX_AGE_S = 120  # §5.2: a poll counts as connected only with a CONNECTED ibkr_paper snapshot this fresh
_AFTER_FROM = "after_from="  # PENDING outage note prefix: the reconnect snapshot's time
BACKFILL_MAX_RETRIES = 3  # ruling R30 I2: automatic re-runs of a FAILED / PARTIAL outage
BACKFILL_RETRY_SPACING = dt.timedelta(hours=1)  # at least this long after the outage's last attempt


def configure_logging(log_dir: Path | None = None) -> logging.Logger:
    """Configure the package logger (stderr WARNING+, logs/desk/worker.log INFO+); call from CLI commands only.

    Modules log via getLogger(__name__) ("event_desk.worker", ...), so the handlers go on the package's top logger; the
    file keeps its runtime name logs/desk/worker.log."""
    target_dir = Path(log_dir) if log_dir is not None else settings.LOGS
    target_dir.mkdir(parents=True, exist_ok=True)
    log_path = target_dir / "worker.log"
    pkg_logger = logging.getLogger(__name__.split(".")[0])  # "event_desk" (was "desk" before the package rename)
    pkg_logger.setLevel(logging.INFO)
    pkg_logger.propagate = False
    fmt = logging.Formatter("%(asctime)sZ %(levelname)s %(name)s: %(message)s")
    fmt.converter = time.gmtime

    has_stream = any(isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler) for h in pkg_logger.handlers)
    if not has_stream:
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(logging.WARNING)
        sh.setFormatter(fmt)
        pkg_logger.addHandler(sh)

    resolved_target = str(log_path.resolve())
    has_file = any(
        isinstance(h, logging.FileHandler) and str(Path(h.baseFilename).resolve()) == resolved_target
        for h in pkg_logger.handlers
    )
    if not has_file:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setLevel(logging.INFO)
        fh.setFormatter(fmt)
        pkg_logger.addHandler(fh)
    return pkg_logger


def _event_log_line(
    event: dict, research: dict, risk_out: dict, submitted: list[dict], *, no_submit: bool, elapsed_s: float
) -> str:
    """One worker.log line per processed event: ids, status, model, decisions and risk/order counts (no prices, no text)."""
    decisions = research.get("decisions") or []
    shown = ",".join(f"{d.get('symbol')}:{str(d.get('action') or '').upper()}" for d in decisions[:8])
    if len(decisions) > 8:
        shown += f",+{len(decisions) - 8}"
    checks = risk_out.get("risk_checks") or []
    approved = sum(1 for rk in checks if rk.get("approved"))
    flags = (" replay" if event.get("replay_mode") else "") + (" no-submit" if no_submit else "")
    return (
        f"event {event.get('event_id')} {event.get('event_type')} -> research {research.get('research_id')} "
        f"{research.get('status')} model={research.get('model') or '-'} decisions=[{shown or '-'}] "
        f"tools={len(research.get('tool_calls') or [])} risk_approved={approved}/{len(checks)} "
        f"orders={len(risk_out.get('orders') or [])} sent={len(submitted)} {elapsed_s:.1f}s{flags}"
    )


def _bf_dec(val) -> Decimal:
    try:
        return Decimal(str(val)) if val is not None else Decimal("0")
    except ArithmeticError:
        return Decimal("0")


def _bf_sessions_after(t: dt.datetime, now_utc: dt.datetime, stop_after: int) -> int:
    """XNYS sessions after `t`'s New York date up to and including now's New York date (counting stops past stop_after)."""
    d = t.astimezone(settings.NY).date()
    today = now_utc.astimezone(settings.NY).date()
    n = 0
    while n <= stop_after:
        d = calendar.next_trading_day(d)
        if d > today:
            break
        n += 1
    return n


def _bf_close_ids(row_id: int, research_id: str, sym: str, attempt: int) -> tuple[str, str]:
    """(order ref, intent key) of close attempt `attempt` (1-based) of a downtime exit row.

    Attempt 1 is `desk:{research_id}:{SYM}:SELL` / `backfill_close:{row_id}`; attempts 2 and 3 add `:{n}` to both
    (the orders table keys on the ref and the intent, and IBKR adopts an open order or fill with the same orderRef)."""
    ref, intent = f"desk:{research_id}:{sym}:SELL", f"backfill_close:{row_id}"
    if attempt > 1:
        ref, intent = f"{ref}:{attempt}", f"{intent}:{attempt}"
    return ref, intent


def _bf_held_qty(sym: str, snap: dict) -> Decimal:
    """Shares of sym IBKR holds in the snapshot (0 when absent)."""
    for p in snap.get("positions") or []:
        if str(p.get("symbol") or "").upper() == sym and p.get("sec_type", "STK") == "STK":
            return _bf_dec(p.get("quantity"))
    return Decimal("0")


def _bf_working_sell_qty(sym: str, store: store_mod.DeskStore, snap: dict) -> Decimal:
    """SELL quantity already working for sym: active desk SELLs (remaining) plus broker open SELLs the desk does not
    track as active (mirrors the reservation sum in store.reserve_and_create_order)."""
    active = store.list_orders(statuses=store_mod.ACTIVE_ORDER_STATUSES, symbol=sym, limit=500)
    refs = {str(o.get("order_ref") or "") for o in active}
    total = sum((_bf_dec(o.get("remaining_qty")) for o in active if o.get("action") == "SELL"), Decimal("0"))
    for bo in snap.get("open_orders") or []:
        if str(bo.get("symbol") or "").upper() != sym or str(bo.get("action") or "").upper() != "SELL":
            continue
        ref = str(bo.get("order_ref") or "")
        if ref and ref in refs:
            continue
        total += _bf_dec(bo.get("quantity"))
    return total


class DeskWorker:
    def __init__(
        self,
        *,
        cfg: dict,
        store: store_mod.DeskStore,
        market_data: MarketDataService,
        executor: ibkr.PaperExecutor | None = None,
        llm_caller=None,
        clock=settings.utcnow,
        massive_client: data.Massive | None = None,
        kill_switch_path: Path | None = None,
        baseline_path: Path | None = None,
        research_concurrency: int | None = None,
    ):
        self.cfg = cfg
        self.store = store
        self.market_data = market_data
        self.executor = executor
        self._default_caller = None if llm_caller is not None else self._default_llm_caller()
        self.llm_caller = llm_caller or self._default_caller
        self.clock = clock
        self.massive_client = massive_client
        self.kill_switch_path = kill_switch_path or ibkr.KILL_SWITCH
        self.baseline_path = baseline_path or ibkr.BASELINE
        self.research_concurrency = research_concurrency
        self._exec_lock = threading.RLock()
        self._snap_lock = threading.RLock()
        self._last_holdings_snap: dict | None = None
        self._rss_http_state: dict[str, dict[str, str]] = {}
        self._sec_http_state: dict[str, dict[str, str]] = {}
        self._massive_cursor: int = 0
        self._finnhub_cursor: int = 0
        # §5.13 close orders stay disarmed until run_forever(no_submit=False) arms them (fail closed)
        self._no_submit: bool = True
        self._bf_close_notes: set[str] = set()
        self._bf_quotes_left = BACKFILL_CLOSE_MAX_QUOTES_PER_PASS  # reset at the start of each close pass (R40)
        # §5.2-§5.3 downtime backfill (ruling R27): a gap found at reconnect is stored as a PENDING downtime_outages
        # row; the next completed reconcile hands every PENDING row (this run's or a previous run's) to one thread
        self._bf_jobs: dict[str, concurrent.futures.Future] = {}
        self._bf_pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._bf_peaks_stash: dict[str, dict] = {}  # outage id -> peaks read before a not-connected poll's exit check
        self._bf_peaks: dict[str, dict] = {}  # outage id -> pre-outage peaks of a detected gap, until handed over
        self._bf_waits = 0  # reconciles in a row that could not start the PENDING outages
        self._bf_notes: set[str] = set()  # backfill-trigger warnings already logged in this run
        self._bf_recovered = False  # RUNNING outages of a previous process set back to PENDING (first completed reconcile)

    def _default_llm_caller(self):
        return llm.make_caller(self.cfg)

    def effective_concurrency(self, max_workers: int | None = None) -> int:
        if max_workers is not None:
            return max(1, int(max_workers))
        if self.research_concurrency is not None:
            return max(1, int(self.research_concurrency))
        if self.llm_caller is not self._default_caller:
            return 1
        return max(1, int(self.cfg.get("worker", {}).get("research_concurrency", 3)))

    def _current_session(self, now_utc: dt.datetime) -> str:
        cutoff = int(self.cfg.get("execution", {}).get("moo_cutoff_minutes_before_open", 5))
        return calendar.session_info(now_utc, moo_cutoff_minutes=cutoff)["session"]

    def receive_news_event(self, raw_item: dict, transport: str = "push", replay_mode: bool = False) -> dict:
        """Normalize, associate with ETFs (without presetting direction), and persist immediately."""
        now_utc = self.clock()
        if transport == "push" and "id" not in raw_item:
            item = news.normalize_push_news(raw_item, now_utc)
        else:
            item = dict(raw_item)
            item.setdefault("transport", transport)
            item.setdefault("received_utc", now_utc.isoformat(timespec="seconds"))
            if not item.get("id"):
                item["id"] = news.item_id(str(item.get("url") or ""), str(item.get("title") or ""))
        mapped, reasons = taxonomy.match_news(item, self.cfg)
        session_name = self._current_session(now_utc)
        max_age_h = float(self.cfg.get("news", {}).get("max_trigger_news_age_hours", 6))
        is_noise = False
        if not replay_mode and transport != "push":
            is_noise, _ = news.is_noise_news(item, self.cfg)
        inserted, event_id = self.store.ingest_news_item(
            item=item,
            mapped_etfs=mapped,
            match_reasons=reasons,
            now_utc=now_utc,
            market_session=session_name,
            replay_mode=replay_mode,
            max_trigger_age_hours=None if replay_mode else max_age_h,
            skip_trigger=is_noise,
        )
        return {
            "news_id": item["id"],
            "inserted": inserted,
            "mapped_etfs": mapped,
            "match_reasons": reasons,
            "event_id": event_id,
        }

    def _ingest_polled_items(self, items: list[dict]) -> tuple[int, list[str]]:
        created_events: list[str] = []
        new_items = 0
        for it in items:
            res = self.receive_news_event(it, transport="poll", replay_mode=False)
            if res["inserted"]:
                new_items += 1
            if res["event_id"] and res["event_id"] not in created_events:
                created_events.append(res["event_id"])
        return new_items, created_events

    def poll_news_once(self, include_massive: bool = True, opener=None) -> dict:
        """Poll RSS feeds (with conditional GET) and optionally Massive news."""
        now_utc = self.clock()
        kw = {"opener": opener} if opener is not None else {}
        rss_items, rss_status = news.poll_rss(self.cfg, now_utc, self._rss_http_state, **kw)
        all_items = list(rss_items)
        massive_status = {}
        if include_massive and self.massive_client is not None:
            batch_sz = int(self.cfg.get("news", {}).get("massive_tickers_per_poll", 3))
            m_items, massive_status = news.poll_massive(
                self.cfg, self.massive_client, now_utc, cursor=self._massive_cursor, batch_size=batch_sz
            )
            tickers_len = max(1, len(self.cfg.get("news", {}).get("massive_tickers", [])))
            self._massive_cursor = (self._massive_cursor + batch_sz) % tickers_len
            all_items.extend(m_items)
        new_items, created_events = self._ingest_polled_items(all_items)
        return {
            "fetched": len(all_items),
            "new_items": new_items,
            "events": created_events,
            "sources": {**rss_status, **massive_status},
        }

    def poll_sec_edgar_once(self, opener=None) -> dict:
        """Poll official SEC EDGAR 8-K Atom feed and ingest universe constituent filings."""
        now_utc = self.clock()
        kw = {"opener": opener} if opener is not None else {}
        items, status = news.poll_sec_edgar_8k(self.cfg, now_utc, self._sec_http_state, **kw)
        new_items, created_events = self._ingest_polled_items(items)
        return {"fetched": len(items), "new_items": new_items, "events": created_events, "sources": status}

    def poll_finnhub_once(self, opener=None) -> dict:
        """Poll Finnhub general + rotating company news when FINNHUB_API_KEY is configured."""
        now_utc = self.clock()
        kw = {"opener": opener} if opener is not None else {}
        fcfg = self.cfg.get("news", {}).get("finnhub", {})
        tickers = list(fcfg.get("company_tickers", []))
        batch_sz = max(1, int(fcfg.get("tickers_per_poll", 2)))
        items, status = news.poll_finnhub(self.cfg, now_utc, cursor=self._finnhub_cursor, **kw)
        if tickers:
            self._finnhub_cursor = (self._finnhub_cursor + batch_sz) % len(tickers)
        new_items, created_events = self._ingest_polled_items(items)
        return {"fetched": len(items), "new_items": new_items, "events": created_events, "sources": status}

    def scan_kline_alerts_once(self, symbols: list[str] | None = None, as_of_date: dt.date | None = None) -> dict:
        """Scan daily K-lines independently of news and enqueue KLINE_ALERT events."""
        now_utc = self.clock()
        session_name = self._current_session(now_utc)
        targets = symbols or [e.symbol for e in self.cfg.get("etfs") or []]
        created: list[str] = []
        scanned = 0
        for sym in targets:
            bars = self.market_data.get_daily_bars(sym, as_of_date=as_of_date)
            analysis = kline.analyze(bars)
            if analysis is None:
                continue
            scanned += 1
            if analysis["alerts"]:
                ins, ev_id = self.store.ingest_kline_alert_event(
                    symbol=sym,
                    bar_date=analysis["asof"],
                    alerts=analysis["alerts"],
                    features=analysis["features"],
                    now_utc=now_utc,
                    market_session=session_name,
                    replay_mode=False,
                )
                if ins and ev_id:
                    created.append(ev_id)
        return {"scanned": scanned, "events_created": created}

    def scan_mtf_setups_once(self, symbols: list[str] | None = None, only_rth: bool = True) -> dict:
        """Scan 1D + 1H + 5m 20MA resonance during RTH and enqueue MTF_SETUP events."""
        mcfg = self.cfg.get("mtf", {})
        if not mcfg.get("enabled", True) or not mcfg.get("scan_enabled", True):
            return {"scanned": 0, "skipped": True, "reason": "disabled", "events_created": []}
        now_utc = self.clock()
        session_name = self._current_session(now_utc)
        if only_rth and session_name != "RTH":
            return {"scanned": 0, "skipped": True, "reason": f"session={session_name}", "events_created": []}
        cooldown = int(mcfg.get("cooldown_minutes", 60))
        as_of_ny = now_utc.astimezone(settings.NY).date()
        targets = symbols or [e.symbol for e in self.cfg.get("etfs") or []]
        scanned = 0
        created: list[str] = []
        for sym in targets:
            daily_bars = self.market_data.get_daily_bars(sym, as_of_date=as_of_ny)
            h1_res = self.market_data.get_timeframe_bars(sym, "1h", now_utc, limit=80, as_of_utc=now_utc)
            m5_res = self.market_data.get_timeframe_bars(sym, "5m", now_utc, limit=80, as_of_utc=now_utc)
            res = mtf.analyze_mtf(
                sym,
                daily_bars,
                h1_res.bars,
                m5_res.bars,
                cfg=self.cfg,
                as_of_utc=now_utc,
                h1_meta={"source": h1_res.source, "delayed": h1_res.delayed},
                m5_meta={"source": m5_res.source, "delayed": m5_res.delayed},
            )
            scanned += 1
            setup_code = res.get("setup_code")
            if setup_code in mtf.TRIGGERABLE_SETUPS:
                bar_utc = str(res["timeframes"]["5m"].get("asof") or now_utc.isoformat(timespec="seconds"))
                ins, ev_id = self.store.ingest_mtf_setup_event(
                    symbol=sym,
                    setup_code=setup_code,
                    bar_utc=bar_utc,
                    summary=res["summary_zh"],
                    payload={
                        "setup_code": setup_code,
                        "active_setups": res.get("active_setups") or [setup_code],
                        "alignment": res["alignment"],
                        "timeframes": res["timeframes"],
                        "sources": res["sources"],
                    },
                    now_utc=now_utc,
                    market_session=session_name,
                    cooldown_minutes=cooldown,
                    replay_mode=False,
                )
                if ins and ev_id:
                    created.append(ev_id)
        return {"scanned": scanned, "skipped": False, "events_created": created}

    def scan_kline_watches_once(self, *, only_rth_intraday: bool = True) -> dict:
        """Evaluate active AI K-line watches against latest bars and emit one-shot KLINE_WATCH events."""
        now_utc = self.clock()
        expired = self.store.expire_kline_watches(now_utc)
        if expired:
            logger.info("kline watches expired: %d", expired)
        active = self.store.list_kline_watches(status="ACTIVE", limit=50)
        if not active:
            return {"checked": 0, "expired": expired, "events_created": []}
        session_name = self._current_session(now_utc)
        as_of_ny = now_utc.astimezone(settings.NY).date()
        bar_cache: dict[tuple[str, str], list] = {}
        checked = 0
        created: list[str] = []
        for w in active:
            sym = str(w["symbol"]).upper()
            tf = str(w["timeframe"]).lower()
            if tf in ("5m", "1h") and only_rth_intraday and session_name != "RTH":
                continue
            key = (sym, tf)
            if key not in bar_cache:
                if tf == "1d":
                    bar_cache[key] = self.market_data.get_daily_bars(sym, as_of_date=as_of_ny)
                else:
                    res = self.market_data.get_timeframe_bars(sym, tf, now_utc, limit=80, as_of_utc=now_utc, refresh=True)
                    bar_cache[key] = res.bars if res.available else []
            bars = bar_cache[key]
            checked += 1
            ev_res = watches.evaluate_watch(w, bars)
            if ev_res.get("triggered"):
                ok, ev_id = self.store.trigger_kline_watch(
                    watch_id=w["watch_id"],
                    trigger_price=ev_res.get("trigger_price") or "0",
                    bar_utc=ev_res.get("bar_utc") or now_utc.isoformat(timespec="seconds"),
                    detail=ev_res.get("detail") or "",
                    now_utc=now_utc,
                    market_session=session_name,
                )
                if ok and ev_id:
                    created.append(ev_id)
                    logger.info(
                        "kline watch %s triggered: %s %s %s -> event %s", w["watch_id"], sym, tf, w.get("condition"), ev_id
                    )
        return {"checked": checked, "expired": expired, "events_created": created}

    def refresh_holdings_snapshot(self, probe_writable: bool = False, *, max_age_seconds: float = 0.0) -> dict:
        with self._snap_lock:
            now_utc = self.clock()
            if not probe_writable and max_age_seconds > 0 and self._last_holdings_snap is not None:
                taken_raw = self._last_holdings_snap.get("taken_utc")
                if taken_raw:
                    try:
                        age = (now_utc - settings.parse_utc(taken_raw)).total_seconds()
                        if 0 <= age <= max_age_seconds:
                            return dict(self._last_holdings_snap)
                    except Exception:
                        pass
            if self.executor is not None:
                snap = self.executor.fetch_snapshot(probe_writable=probe_writable)
            else:
                snap = {
                    "source": "unavailable",
                    "account": "",
                    "port": int(self.cfg.get("execution", {}).get("port", ibkr.PAPER_PORT)),
                    "taken_utc": now_utc.isoformat(timespec="seconds"),
                    "connection_status": "DISCONNECTED",
                    "readonly_only": True,
                    "connection_note": "no IBKR executor configured",
                    "values": {},
                    "positions": [],
                    "open_orders": [],
                }
            self.store.save_holdings_snapshot(snap)
            self._last_holdings_snap = snap
            return snap

    def process_event(self, event: dict, *, no_submit: bool = False, probe_writable: bool = False) -> dict:
        event_id = event["event_id"]
        t_start = time.monotonic()
        is_replay = bool(event.get("replay_mode"))
        pre_ttl = 0.0 if probe_writable else float(self.cfg.get("worker", {}).get("holdings_cache_seconds", 15))
        snap = self.refresh_holdings_snapshot(probe_writable=probe_writable, max_age_seconds=pre_ttl)

        review_factory = None  # injected callers (tests) are reused for the risk review; never build a real one for them
        if self.llm_caller is not self._default_caller:
            caller = self.llm_caller
        else:
            routed_model = llm.select_model(
                self.cfg,
                trigger_type=str(event.get("event_type") or ""),
                market_session=str(event.get("market_session") or ""),
                trigger_source=str(event.get("source") or ""),
            )
            caller = llm.make_caller(self.cfg, model_override=routed_model or None)

            def review_factory(timeout_s: int, _model=routed_model):
                return risk_review.make_review_caller(self.cfg, model_override=_model or None, timeout_seconds=timeout_s)

        research = agent.run_research(
            event=event,
            store=self.store,
            market_data=self.market_data,
            holdings_snapshot=snap,
            cfg=self.cfg,
            caller=caller,
            clock=self.clock,
            is_replay=is_replay,
            review_caller_factory=review_factory,
        )

        # Serialize post-research snapshot, risk buying-power reservation, and broker submission
        has_actionable = any(
            str(d.get("action") or "").upper() in ("BUY", "SELL") for d in (research.get("decisions") or [])
        )
        with self._exec_lock:
            if not is_replay and self.executor is not None and has_actionable:
                snap = self.refresh_holdings_snapshot(probe_writable=False, max_age_seconds=0.0)

            now_utc = self.clock()
            risk_out = risk.evaluate_and_reserve(
                research_run=research,
                event=event,
                proposals=research.get("decisions") or [],
                holdings_snapshot=snap,
                market_data=self.market_data,
                store=self.store,
                cfg=self.cfg,
                now_utc=now_utc,
                is_replay=is_replay,
                kill_switch_path=self.kill_switch_path,
                baseline_path=self.baseline_path,
            )

            submitted_orders: list[dict] = []
            if not is_replay and not no_submit and self.executor is not None:
                for order_req in risk_out["orders"]:
                    res = self.executor.submit_order(order_req, self.store)
                    submitted_orders.append(res)
                    self.store.update_research_latency(
                        research["research_id"],
                        {
                            "order_sent_utc": res.get("sent_utc"),
                            "broker_ack_utc": res.get("broker_ack_utc"),
                        },
                    )
            elif no_submit:
                for order_req in risk_out["orders"]:
                    self.store.update_order_state(
                        order_req["order_ref"],
                        status="BLOCKED",
                        completed_utc=now_utc.isoformat(timespec="seconds"),
                        messages=["--no-submit: order blocked before broker"],
                    )
            if submitted_orders:
                with self._snap_lock:
                    self._last_holdings_snap = None

        final_ev_status = "DONE" if research["status"] in ("OK", "INSUFFICIENT_DATA", "STALE_DATA") else "FAILED"
        self.store.mark_event_status(event_id, final_ev_status, self.clock())
        try:
            logger.log(
                logging.INFO if final_ev_status == "DONE" else logging.WARNING,
                "%s",
                _event_log_line(
                    event, research, risk_out, submitted_orders, no_submit=no_submit, elapsed_s=time.monotonic() - t_start
                ),
            )
        except Exception:  # a log line must never fail an event that is already processed
            logger.debug("event log line failed for %s", event_id, exc_info=True)
        return {
            "event_id": event_id,
            "research": research,
            "risk": risk_out,
            "orders": submitted_orders,
        }

    def process_pending_events(
        self,
        *,
        no_submit: bool = False,
        limit: int = 20,
        max_workers: int | None = None,
    ) -> list[dict]:
        workers = self.effective_concurrency(max_workers)
        if workers <= 1:
            processed: list[dict] = []
            for _ in range(limit):
                ev = self.store.claim_next_pending_event(self.clock())
                if ev is None:
                    break
                processed.append(self.process_event(ev, no_submit=no_submit))
            return processed

        processed = []
        claimed = 0
        in_flight: dict[concurrent.futures.Future, dict] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                while claimed < limit and len(in_flight) < workers:
                    ev = self.store.claim_next_pending_event(self.clock())
                    if ev is None:
                        break
                    claimed += 1
                    fut = pool.submit(self.process_event, ev, no_submit=no_submit)
                    in_flight[fut] = ev
                if not in_flight:
                    break
                done, _ = concurrent.futures.wait(
                    list(in_flight.keys()),
                    return_when=concurrent.futures.FIRST_COMPLETED,
                )
                for fut in done:
                    ev = in_flight.pop(fut)
                    try:
                        processed.append(fut.result())
                    except Exception as exc:
                        err_msg = f"{type(exc).__name__}: {exc}"
                        logger.exception("Worker task failed for event %s", ev["event_id"])
                        self.store.mark_event_status(ev["event_id"], "FAILED", self.clock(), error=err_msg)
                        processed.append({"event_id": ev["event_id"], "error": err_msg})
        return processed

    def poll_macro_once(self, fetcher=None) -> dict:
        if not self.cfg.get("macro", {}).get("enabled", True):
            return {"status": "DISABLED"}
        snap = macro.fetch_macro_snapshot(self.cfg, now_utc=self.clock(), fetcher=fetcher)
        self.store.save_macro_snapshot(snap)
        return snap

    def check_exits_once(self) -> list[dict]:
        snap = self.store.latest_holdings_snapshot() or self.refresh_holdings_snapshot(probe_writable=False)
        now_utc = self.clock()
        connected = self._bf_poll_connected(snap, now_utc)
        # §5.3: both hooks run before check_position_exits, which rewrites the watermarks; neither raises
        if connected:
            self._bf_detect_gap(snap, now_utc)
        else:
            self._bf_stash_peaks(now_utc)
        result = exits.check_position_exits(
            holdings_snapshot=snap,
            store=self.store,
            market_data=self.market_data,
            cfg=self.cfg,
            now_utc=now_utc,
            is_replay=False,
        )
        try:
            self.send_backfill_closes_once()
        except Exception:  # §5.13 must never break the exit check; the next poll re-evaluates from stored state
            logger.exception("backfill close pass failed")
        if connected:
            try:
                self.store.set_heartbeat(now_utc)
            except Exception:
                logger.exception("downtime heartbeat write failed")
        return result

    # ------------------------------------------------------------------ §5.2-§5.3 downtime backfill trigger
    @staticmethod
    def _bf_poll_connected(snap: dict | None, now_utc: dt.datetime) -> bool:
        """True when this exit poll saw a CONNECTED ibkr_paper snapshot no older than 120 s (the heartbeat rule)."""
        try:
            if not snap or snap.get("source") != "ibkr_paper" or str(snap.get("connection_status") or "") != "CONNECTED":
                return False
            age_s = (now_utc - settings.parse_utc(snap["taken_utc"])).total_seconds()
            return 0 <= age_s <= HEARTBEAT_SNAPSHOT_MAX_AGE_S
        except Exception:
            return False

    def _bf_note_once(self, key: str, msg: str, *args, level: int = logging.WARNING, exc: bool = False) -> None:
        if key not in self._bf_notes:
            self._bf_notes.add(key)
            logger.log(level, msg, *args, exc_info=exc)

    def _bf_read_peaks(self, gap_start: dt.datetime, now_utc: dt.datetime) -> dict:
        """{(symbol, entry_order_ref): peak at gap_start}; read-only."""
        pre = backfill_state.capture_outage_state(self.store, self.cfg, gap_start=gap_start, gap_end=now_utc, basis="heartbeat")
        return {(p.symbol, p.entry_order_ref): p.peak for p in pre.positions}

    def _bf_stash_peaks(self, now_utc: dt.datetime) -> None:
        """A poll that is not connected (IB Gateway down, or a stale snapshot right after a restart): keep the peaks at
        the last heartbeat once, before this poll's exit check can rewrite the watermarks. Never raises."""
        oid = ""
        try:
            if not backfill_rules.backfill_enabled(self.cfg):
                return
            hb = self.store.get_heartbeat()
            if hb is None:
                return
            oid = backfill_rules.outage_id_for(hb.astimezone(dt.timezone.utc))
            if oid in self._bf_peaks_stash or oid in self._bf_peaks:
                return
            self._bf_peaks_stash[oid] = self._bf_read_peaks(hb, now_utc)
        except Exception:
            self._bf_note_once("stash:" + oid, "downtime backfill %s: pre-outage peak read failed; live exits continue", oid or "-", exc=True)

    def _bf_detect_gap(self, snap: dict, now_utc: dt.datetime) -> None:
        """Ruling R27: record an outage found from the heartbeat as a PENDING downtime_outages row (each outage its own
        row), then keep its pre-outage peaks in memory. Never raises into the exit poll."""
        oid = ""
        try:
            if not backfill_rules.backfill_enabled(self.cfg):
                return
            min_gap = int((self.cfg.get("downtime_backfill") or {}).get("min_gap_minutes", 10))
            gap = backfill_rules.find_gap(self.store.get_heartbeat(), now_utc, min_gap)
            if gap is None:
                self._bf_peaks_stash.clear()  # short blips: their stashed peaks are not needed
                return
            gap_start, gap_end = gap
            oid = backfill_rules.outage_id_for(gap_start.astimezone(dt.timezone.utc))
            if any(r["outage_id"] == oid for r in self.store.list_downtime_outages()):
                return  # already recorded (e.g. the last heartbeat write failed): keep the first record and peaks
            self.store.upsert_outage(
                {
                    "outage_id": oid,
                    "gap_start_utc": gap_start,
                    "gap_end_utc": gap_end,
                    "detected_utc": now_utc,
                    "basis": "heartbeat",
                    "status": "PENDING",
                    # the reconnect snapshot: the after-gap holdings are read from it. run_backfill replaces the note;
                    # after_from_utc keeps it for a retry or a restart mid-run (ruling R30 I2)
                    "note": _AFTER_FROM + settings.parse_utc(snap["taken_utc"]).isoformat(),
                    "after_from_utc": settings.parse_utc(snap["taken_utc"]),
                    "updated_utc": now_utc,
                }
            )
            logger.info("downtime gap detected: start=%s end=%s basis=%s", gap_start.isoformat(), gap_end.isoformat(), "heartbeat")
        except Exception:
            self._bf_note_once(
                "detect:" + oid,
                "downtime backfill %s: gap could not be recorded; live exits continue (use the backfill command)",
                oid or "-",
                exc=True,
            )
            return
        try:
            peaks = self._bf_peaks_stash.pop(oid, None)
            if peaks is None:  # nothing stashed: this poll is still before its own exit check
                peaks = self._bf_read_peaks(gap_start, now_utc)
            self._bf_peaks[oid] = peaks
        except Exception:
            self._bf_note_once(
                "peaks:" + oid,
                "downtime backfill %s: pre-outage peaks unavailable; the backfill uses the stored state",
                oid,
                exc=True,
            )

    def _bf_after_reconcile(self, res: dict, snap: dict | None) -> None:
        """After a completed reconcile (gap fills are in order_fills), capture each PENDING outage's state and hand it
        to the backfill thread, oldest gap first. Completed = no broker error and a fresh CONNECTED snapshot after it.

        PENDING rows of a previous worker run are picked up the same way (their peaks come from the stored state). A
        row whose capture or submit fails stays PENDING and is retried after the next reconcile. Before that, a completed
        reconcile re-queues RUNNING rows of a previous process and due FAILED / PARTIAL retries (_bf_requeue)."""
        if not backfill_rules.backfill_enabled(self.cfg):
            return
        completed = not (isinstance(res, dict) and res.get("error")) and self._bf_poll_connected(snap, self.clock())
        if completed:
            self._bf_requeue(self.clock())
        pending = self.store.list_downtime_outages(("PENDING",))
        if not pending:
            self._bf_waits = 0
            return
        if not completed:
            self._bf_waits += 1
            if self._bf_waits > 10:
                for r in pending:
                    self._bf_note_once(
                        "wait:" + r["outage_id"],
                        "downtime backfill %s: still PENDING after %d reconciles (none reached IB Gateway with a fresh snapshot)",
                        r["outage_id"],
                        self._bf_waits,
                    )
            return
        self._bf_waits = 0
        for r in pending:
            oid = r["outage_id"]
            fut = self._bf_jobs.get(oid)
            if fut is not None:
                if fut.done():  # its run ended without moving the row on (e.g. disabled meanwhile): no hot retry loop
                    self._bf_note_once("stuck:" + oid, "downtime backfill %s: still PENDING after its run; retried after a restart", oid)
                continue
            try:
                note = str(r.get("note") or "")
                if note.startswith(_AFTER_FROM):
                    after_from = settings.parse_utc(note[len(_AFTER_FROM) :])
                else:  # a re-queued row: run_backfill replaced the note, the column keeps the reconnect snapshot time
                    after_from = settings.parse_utc(r["after_from_utc"]) if r.get("after_from_utc") else None
                state = backfill_state.capture_outage_state(
                    self.store,
                    self.cfg,
                    gap_start=settings.parse_utc(r["gap_start_utc"]),
                    gap_end=settings.parse_utc(r["gap_end_utc"]),
                    basis=r.get("basis") or "heartbeat",
                    after_from=after_from,
                )
                peaks = self._bf_peaks.get(oid)
                if peaks is not None:
                    state = dataclasses.replace(
                        state,
                        positions=tuple(
                            dataclasses.replace(pos, peak=peaks[(pos.symbol, pos.entry_order_ref)])
                            if (pos.symbol, pos.entry_order_ref) in peaks
                            else pos
                            for pos in state.positions
                        ),
                    )
                self._bf_jobs[oid] = self._bf_executor().submit(self._bf_run_job, state)
                self._bf_peaks.pop(oid, None)
                logger.info("downtime backfill %s: started in the background", oid)
            except Exception:
                self._bf_note_once("start:" + oid, "downtime backfill %s: could not start; retried after the next reconcile", oid, exc=True)

    def _bf_requeue(self, now_utc: dt.datetime) -> None:
        """Ruling R30 I2, after a completed reconcile; never raises.

        - Once per process: RUNNING rows left by a previous process (a restart mid-run) go back to PENDING. Rows of
          this process's own jobs are never touched.
        - Outages of the manual command (basis "manual") are never re-queued: a RUNNING one may still be running in
          that process, and a FAILED / PARTIAL one (cache-only, perhaps --force over up-time) is re-run by hand.
        - FAILED / PARTIAL rows go back to PENDING at most BACKFILL_MAX_RETRIES times, each at least
          BACKFILL_RETRY_SPACING after the outage's last attempt (its last update or last retry). A PARTIAL re-run
          retries only failed researches and symbols without bars (ruling R22)."""
        try:
            if not self._bf_recovered:
                for r in self.store.list_downtime_outages(("RUNNING",)):
                    oid = r["outage_id"]
                    if oid in self._bf_jobs or r.get("basis") == "manual":
                        continue
                    if self.store.requeue_outage(oid, from_statuses=("RUNNING",), now_utc=now_utc):
                        logger.warning("downtime backfill %s: left RUNNING by a previous desk process; set back to PENDING", oid)
                self._bf_recovered = True
            for r in self.store.list_downtime_outages(("FAILED", "PARTIAL")):
                oid = r["outage_id"]
                if r.get("basis") == "manual":
                    continue
                fut = self._bf_jobs.get(oid)
                if fut is not None and not fut.done():
                    continue
                tries = int(r.get("retry_count") or 0)
                if tries >= BACKFILL_MAX_RETRIES:
                    continue
                last = settings.parse_utc(r["updated_utc"])
                if r.get("last_retry_utc"):
                    last = max(last, settings.parse_utc(r["last_retry_utc"]))
                if now_utc - last < BACKFILL_RETRY_SPACING:
                    continue
                if self.store.requeue_outage(oid, from_statuses=("FAILED", "PARTIAL"), now_utc=now_utc, max_retries=BACKFILL_MAX_RETRIES):
                    self._bf_jobs.pop(oid, None)  # its finished run must not block the new one
                    logger.info("downtime backfill %s: %s, retry %d of %d", oid, r["status"], tries + 1, BACKFILL_MAX_RETRIES)
        except Exception:
            self._bf_note_once("requeue", "downtime backfill: re-queueing RUNNING / FAILED / PARTIAL outages failed", exc=True)

    def _bf_executor(self) -> concurrent.futures.ThreadPoolExecutor:
        if self._bf_pool is None:
            self._bf_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="desk-backfill")
        return self._bf_pool

    def _bf_shutdown_pool(self) -> None:
        """Stop the backfill thread without waiting. An outage row it leaves RUNNING is set back to PENDING by the next
        desk process's first completed reconcile (_bf_requeue); run_backfill marks its leftover RUNNING research runs
        FAILED on its next start."""
        pool, self._bf_pool = self._bf_pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def _bf_caller_factory(self, model: str):
        if self._default_caller is None:  # a caller was injected (tests, offline): use it for every model
            return self.llm_caller
        return llm.make_caller(self.cfg, model_override=model or None)

    def _bf_run_job(self, state) -> dict | None:
        """Background body: run_backfill with the worker's own market-data client; never raises."""
        try:
            return backfill.run_backfill(
                store=self.store,
                cfg=self.cfg,
                market_data=self.market_data,
                caller_factory=self._bf_caller_factory,
                state=state,
                clock=self.clock,
            )
        except Exception:
            logger.exception("downtime backfill %s: background run failed", state.outage_id)
            return None

    def _bf_close_note(self, msg: str, level: int = logging.INFO, *, key: str | None = None) -> None:
        """Log a §5.13 hold-back reason once per worker run (the exit poll repeats every ~20 s); with `key`, once per
        key (a message whose wording varies)."""
        k = key or msg
        if k not in self._bf_close_notes:
            self._bf_close_notes.add(k)
            logger.log(level, "backfill close: %s", msg)

    def _bf_close_allowed_by_config(self) -> bool:
        """§5.13 testing mode: backfill on, paper port, execution.mode exactly paper_submit, not --no-submit, an
        executor and a DU paper account. Anything else (missing keys included) is off."""
        if not backfill_rules.backfill_enabled(self.cfg):
            return False
        if (self.cfg.get("execution") or {}).get("mode") != "paper_submit":
            return False
        if self._no_submit or self.executor is None:
            return False
        return settings.configured_paper_account(self.cfg).startswith("DU")

    @staticmethod
    def _bf_close_snapshot_block(snap: dict | None, now_utc: dt.datetime) -> str | None:
        """Why the latest holdings snapshot cannot size a close order, or None when it is CONNECTED, writable and fresh."""
        if not snap:
            return "no holdings snapshot yet"
        if snap.get("source") != "ibkr_paper":
            return "holdings snapshot is not from IBKR paper"
        if str(snap.get("connection_status") or "") != "CONNECTED":
            return "holdings snapshot is not CONNECTED"
        if snap.get("readonly_only"):
            return "IB Gateway is read-only"
        try:
            if int(snap.get("port") or 0) != ibkr.PAPER_PORT:
                return "holdings snapshot is not from the paper port"
            age_s = (now_utc - settings.parse_utc(snap["taken_utc"])).total_seconds()
        except (KeyError, TypeError, ValueError):
            return "holdings snapshot time is unreadable"
        if age_s < 0:
            return "holdings snapshot is dated in the future"
        if age_s > BACKFILL_CLOSE_SNAPSHOT_MAX_AGE_S:
            return f"holdings snapshot is older than {BACKFILL_CLOSE_SNAPSHOT_MAX_AGE_S} s"
        return None

    def _bf_close_target(self, now_utc: dt.datetime) -> tuple[str, dt.date, dt.datetime] | None:
        """(execution policy, session date, its end) for a close order sent now, or None while it must wait (R32).

        - XNYS regular hours (desk calendar, half days included): INTRADAY_LMT, a marketable LMT DAY SELL for today's
          session, sent at once (the user's 「補登之後即刻賣」); the end is today's close.
        - The last BACKFILL_CLOSE_NO_LMT_BEFORE_CLOSE (5 min) before today's close: wait (R35): a limit sent then could
          be left working when IBKR expires it, which reconcile does not resolve. The after-close pass sends OPG.
        - From today's MOO cutoff until the open: wait. IBKR gets no session date with an OPG order, so one sent now
          could still hit today's auction or be rejected; at the open the regular-hours branch applies.
        - Otherwise (before today's cutoff, after the close, non-trading days): NEXT_SESSION_MOO, a MKT/OPG SELL for
          the next session whose MOO cutoff is still ahead; the end is that cutoff."""
        cutoff_min = int((self.cfg.get("execution") or {}).get("moo_cutoff_minutes_before_open", 5))
        sess = calendar.session_info(now_utc, moo_cutoff_minutes=cutoff_min)
        today = now_utc.astimezone(settings.NY).date()
        if sess["session"] == "RTH":
            close_today = settings.parse_utc(sess["rth_close_utc"])
            if now_utc >= close_today - BACKFILL_CLOSE_NO_LMT_BEFORE_CLOSE:
                return None
            return "INTRADAY_LMT", today, close_today
        if calendar.is_trading_day(today):
            open_today, _ = calendar.session_bounds_utc(today)
            if calendar.moo_cutoff_utc(today, cutoff_min) < now_utc < open_today:
                return None
        target = dt.date.fromisoformat(sess["next_moo_session_date"])
        cutoff_dt = calendar.moo_cutoff_utc(target, cutoff_min)
        if not now_utc <= cutoff_dt:  # cannot happen after the wait above; fail closed if it ever does
            return None
        return "NEXT_SESSION_MOO", target, cutoff_dt

    def send_backfill_closes_once(self) -> list[dict]:
        """§5.13 (testing mode only): one SELL per APPLIED downtime exit whose simulated quantity real SELL fills have
        not matched yet, capped at held minus working SELLs. Timing (R32, see _bf_close_target): during regular hours
        a marketable LMT DAY SELL at once, priced as the desk's INTRADAY_LMT exits (fresh non-delayed quote, spread
        cap, risk._limit_price; no usable quote: nothing sent, the next pass tries again); before today's MOO cutoff,
        after the close and on non-trading days a MKT/OPG SELL for the next session; from the cutoff to the open, wait.

        A row's close that the desk's own cancel-after cancelled, or that was REJECTED before reaching IBKR, may be
        followed by a new one (new intent key and order ref) on a later pass for the still-unmatched quantity (partial
        fills included), BACKFILL_CLOSE_MAX_ATTEMPTS in all, never while one is active, and only when IBKR's held
        quantity matches the desk's records since the previous close was sent (R38, R39; _bf_close_next_attempt).

        Every gate fails closed (sends nothing): config, --no-submit, kill switch, snapshot CONNECTED / writable /
        0..120 s old, unreadable fill times, today's MOO cutoff to the open, no usable quote in regular hours, and
        unmatched quantity above the shares held.

        The status sync and stuck-order recovery run before every gate, config included: they send nothing, and a
        PENDING_SEND close must not keep live SELLs of its symbol blocked after the backfill is switched off."""
        rows = self.store.list_downtime_exits(("APPLIED",))
        self._sync_backfill_close_statuses(rows)
        if not self._bf_close_allowed_by_config():
            return []
        todo: list[tuple[dict, int]] = []
        for r in rows:
            try:
                attempt = self._bf_close_next_attempt(r)
            except Exception:
                logger.exception("backfill close: attempt check failed for downtime exit %s", r.get("id"))
                continue
            if attempt is not None:
                todo.append((r, attempt))
        if not todo:
            return []
        if self._bf_close_target(self.clock()) is None:
            self._bf_close_note(
                "between today's MOO cutoff and the open, or in the last 5 minutes before the close; the close order waits"
            )
            return []
        sent: list[dict] = []
        with self._exec_lock:
            now_utc = self.clock()
            planned = self._bf_close_target(now_utc)  # the lock may have waited; re-check with the fresh clock
            if planned is None:
                return []
            self._bf_quotes_left = BACKFILL_CLOSE_MAX_QUOTES_PER_PASS
            if self.kill_switch_path.exists():
                self._bf_close_note(f"kill switch on ({self.kill_switch_path.name}); no close order sent", logging.WARNING)
                return []
            snap = self.store.latest_holdings_snapshot()
            why = self._bf_close_snapshot_block(snap, now_utc)
            if why:
                self._bf_close_note(f"{why}; retrying on the next poll")
                return []
            fills, bad_times = trades.split_fills(self.store.list_fills())
            if bad_times:
                self._bf_close_note(f"{bad_times} fill(s) have unreadable times; no close order sent", logging.WARNING)
                return []
            gaps = self.store.get_downtime_outage_gaps({str(r["outage_id"]) for r in rows})
            created_at = self.store.get_order_created_utc({f["order_ref"] for f in fills if f.get("action") == "SELL"})
            unmatched = trades.backfill_unmatched(
                fills, [{**r, **gaps.get(str(r["outage_id"]), {})} for r in rows], order_created=created_at
            )
            unmatched_by_sym: dict[str, Decimal] = {}
            for r in rows:
                left = unmatched.get(int(r["id"]))
                if left is not None and left > 0:
                    key = str(r.get("symbol") or "").upper()
                    unmatched_by_sym[key] = unmatched_by_sym.get(key, Decimal("0")) + left
            created: list[str] = []  # close orders created in this pass (sent or not): the cap counts these
            for row, attempt in todo:
                if len(created) >= BACKFILL_CLOSE_MAX_ORDERS_PER_PASS:
                    self._bf_close_note(
                        f"{BACKFILL_CLOSE_MAX_ORDERS_PER_PASS} close orders created in one pass; the rest wait for the next pass",
                        logging.WARNING,
                    )
                    break
                try:
                    res = self._send_one_backfill_close(
                        row, attempt, unmatched, unmatched_by_sym, snap, now_utc, planned, fills=fills, created=created
                    )
                except Exception:
                    logger.exception("backfill close failed for downtime exit %s", row.get("id"))
                    continue
                if res is not None:
                    sent.append(res)
            if sent:
                with self._snap_lock:
                    self._last_holdings_snap = None
        return sent

    def _sync_backfill_close_statuses(self, rows: list[dict]) -> None:
        """Copy each close order's current status onto its downtime_exits row (the trade view reads it).

        Runs before every gate of the pass. A close order of this row (its own ref, or the ref a lost row write never
        recorded) still PENDING_SEND after BACKFILL_CLOSE_STUCK_GRACE_S is moved to PENDING_RECONCILE first, and a
        lost row write is adopted (the row gets the ref; nothing is ever created or sent again). Updates `rows` in place."""
        now_utc = self.clock()
        for r in rows:
            try:
                self._sync_one_backfill_close(r, now_utc)
            except Exception:
                logger.exception("backfill close: status sync failed for downtime exit %s", r.get("id"))

    def _sync_one_backfill_close(self, r: dict, now_utc: dt.datetime) -> None:
        """The row names its latest close attempt (attempts 1..BACKFILL_CLOSE_MAX_ATTEMPTS exist in order; an order
        whose intent key is not this row's attempt is never touched or adopted)."""
        row_id = int(r["id"])
        sym = str(r.get("symbol") or "").upper()
        research_id = str(r.get("research_id") or "").strip()
        latest = None
        if sym and research_id:
            for attempt in range(1, BACKFILL_CLOSE_MAX_ATTEMPTS + 1):
                ref, intent = _bf_close_ids(row_id, research_id, sym, attempt)
                cur = self.store.get_order(ref)
                if cur is None or cur.get("intent_key") != intent:
                    break
                latest = self._bf_recover_stuck_close(cur, now_utc)
        if latest is not None:
            ref = str(latest["order_ref"])
            if ref != r.get("close_order_ref") or latest.get("status") != r.get("close_status"):
                self.store.update_downtime_exit(row_id, close_order_ref=ref, close_status=latest.get("status"))
                r["close_order_ref"], r["close_status"] = ref, latest.get("status")
            return
        ref = r.get("close_order_ref")
        if not ref:
            return  # nothing created for this row
        cur = self.store.get_order(str(ref))
        if cur is None:
            return
        if cur.get("status") != r.get("close_status"):
            self.store.update_downtime_exit(row_id, close_status=cur.get("status"))
            r["close_status"] = cur.get("status")

    def _bf_close_next_attempt(self, row: dict) -> int | None:
        """The close attempt to create for this row now (1 when it has none), or None.

        A row with a close order gets another only when its latest one (as synced onto the row) is this path's own,
        no attempt of the row is active, fewer than BACKFILL_CLOSE_MAX_ATTEMPTS exist, and it ended either CANCELLED
        by the desk's own confirmed cancel-after (BACKFILL_CLOSE_TTL_CANCEL_MSG) or REJECTED before reaching IBKR (no
        broker order id, never sent) (R38). A partial fill does not stop it (R33): the new close is sized from the
        still-unmatched quantity. Any other end (a cancel by anyone else, RECONCILE_NOT_FOUND, a REJECTED IBKR
        acknowledged, EXPIRED, BLOCKED) stops the row's closes with one "check by hand" note. Unmatched quantity, the
        held-quantity check (R39) and every other gate are checked when sending."""
        ref = row.get("close_order_ref")
        if not ref:
            return 1
        row_id = int(row["id"])
        sym = str(row.get("symbol") or "").upper()
        research_id = str(row.get("research_id") or "").strip()
        if not sym or not research_id:
            return None
        attempt = next(
            (n for n in range(1, BACKFILL_CLOSE_MAX_ATTEMPTS + 1) if _bf_close_ids(row_id, research_id, sym, n)[0] == ref),
            None,
        )
        if attempt is None:
            return None  # a ref this path did not make is never followed by another order
        for n in range(1, attempt + 1):
            o = self.store.get_order(_bf_close_ids(row_id, research_id, sym, n)[0])
            if o is not None and o.get("status") in store_mod.ACTIVE_ORDER_STATUSES:
                return None
        cur = self.store.get_order(str(ref))
        if cur is None or cur.get("intent_key") != _bf_close_ids(row_id, research_id, sym, attempt)[1]:
            return None
        status = cur.get("status")
        own_ttl_cancel = status == "CANCELLED" and BACKFILL_CLOSE_TTL_CANCEL_MSG in (cur.get("messages") or [])
        never_reached_ibkr = status == "REJECTED" and cur.get("broker_order_id") is None and not cur.get("sent_utc")
        if not (own_ttl_cancel or never_reached_ibkr):
            if status != "FILLED":
                what = "was cancelled outside the desk (not its own cancel-after)" if status == "CANCELLED" else f"ended {status}"
                self._bf_close_note(
                    f"downtime exit {row_id}: close {ref} {what}; no more close orders for this row, check by hand",
                    logging.WARNING,
                    key=f"stop:{row_id}",
                )
            return None
        if attempt >= BACKFILL_CLOSE_MAX_ATTEMPTS:
            self._bf_close_note(
                f"downtime exit {row_id}: {BACKFILL_CLOSE_MAX_ATTEMPTS} close attempts ended without selling everything; "
                "no more are sent, check by hand",
                logging.WARNING,
                key=f"attempts:{row_id}",
            )
            return None
        return attempt + 1

    def _bf_recover_stuck_close(self, order: dict, now_utc: dt.datetime) -> dict:
        """Move a close order that can no longer get a status to PENDING_RECONCILE, so reconcile finds it at IBKR or
        marks it RECONCILE_NOT_FOUND (which frees the reserved shares). It is never re-sent.

        - PENDING_SEND after BACKFILL_CLOSE_STUCK_GRACE_S: submit_order never gave it a status (interrupt, kill,
          failed write). An unreadable created_utc counts as past the grace.
        - R37: an LMT still PRE_SUBMITTED / SUBMITTED / PARTIALLY_FILLED BACKFILL_CLOSE_LMT_STUCK_GRACE_S after its
          cancel_after_utc. IBKR drops a cancelled, expired or rejected order from openTrades (ib_async DoneStates)
          and reconcile only resolves PENDING_RECONCILE orders that are gone, so without this a cancel confirmed late,
          a cancel in TWS or an end-of-day expiry would keep the shares reserved against live SELLs. If IBKR still
          lists it, reconcile sets its live status again (and its cancel-after cancels it)."""
        status = order.get("status")
        ref = str(order["order_ref"])
        if status == "PENDING_SEND":
            try:
                age_s = (now_utc - settings.parse_utc(order["created_utc"])).total_seconds()
            except (KeyError, TypeError, ValueError):
                age_s = None
            if age_s is not None and age_s < BACKFILL_CLOSE_STUCK_GRACE_S:
                return order
            msg = "backfill close: no submit status after the grace; reconcile decides"
        elif status in ("PRE_SUBMITTED", "SUBMITTED", "PARTIALLY_FILLED") and order.get("order_type") == "LMT":
            if not order.get("cancel_after_utc"):
                return order
            try:
                past_s = (now_utc - settings.parse_utc(order["cancel_after_utc"])).total_seconds()
            except (TypeError, ValueError):
                past_s = None
            if past_s is not None and past_s < BACKFILL_CLOSE_LMT_STUCK_GRACE_S:
                return order
            msg = "backfill close: still active after its cancel-after; reconcile decides"
        else:
            return order
        self.store.update_order_state(ref, status="PENDING_RECONCILE", messages=[*(order.get("messages") or []), msg])
        logger.warning("backfill close %s: %s -> PENDING_RECONCILE (%s)", ref, status, msg)
        return self.store.get_order(ref) or {**order, "status": "PENDING_RECONCILE"}

    def _bf_close_hold_reason(self, row: dict, sym: str, fills: list[dict], now_utc: dt.datetime) -> str | None:
        """Why this row's close is held back (not tied to the position IBKR holds now), or None.

        A desk BUY of the symbol filled after the simulated exit: the shares held may belong to that new trade.
        The simulated exit is older than BACKFILL_CLOSE_MAX_AGE_SESSIONS sessions (counted from its fill_utc)."""
        try:
            sim_t = settings.parse_utc(row["fill_utc"])
        except (KeyError, TypeError, ValueError):
            return "simulated exit time is unreadable"
        for f in fills:
            if f.get("action") == "BUY" and str(f.get("symbol") or "").upper() == sym:
                if settings.parse_utc(f["fill_utc"]) > sim_t:
                    return f"a desk BUY of {sym} filled after the simulated exit (the shares may be a new trade)"
        if _bf_sessions_after(sim_t, now_utc, BACKFILL_CLOSE_MAX_AGE_SESSIONS) > BACKFILL_CLOSE_MAX_AGE_SESSIONS:
            return f"the simulated exit is older than {BACKFILL_CLOSE_MAX_AGE_SESSIONS} sessions"
        return None

    def _bf_close_retry_block(
        self, row_id: int, research_id: str, sym: str, attempt: int, snap: dict, fills: list[dict]
    ) -> str | None:
        """Why close attempt `attempt` (> 1) must not be sent now, or None. Anything unreadable fails closed.

        - The holdings snapshot must be taken after the previous close's last recorded time.
        - R39: IBKR's held quantity in it must equal the held quantity recorded when the previous close was sent
          (`held_qty` in that close's risk_checks account_snapshot, with its snapshot's `taken_utc`) plus the desk's
          recorded fills of the symbol after that snapshot up to this one (SELL minus, BUY plus; the previous close's
          own fills included). Fewer shares means a fill the desk never recorded (e.g. one between reconcile's fills
          read and a confirmed cancel): a new close sized from the desk's records could then sell another lot, so it
          is held back (check by hand). The check repeats every pass, so a fill reconcile records later clears it."""
        prev = self.store.get_order(_bf_close_ids(row_id, research_id, sym, attempt - 1)[0]) or {}
        try:
            ended = max(settings.parse_utc(prev[k]) for k in ("completed_utc", "broker_ack_utc", "sent_utc", "created_utc") if prev.get(k))
            taken = settings.parse_utc(snap["taken_utc"])
        except (KeyError, TypeError, ValueError):
            return "the previous close's times are unreadable"
        if taken <= ended:
            return "waiting for a holdings snapshot taken after the previous close ended"
        risk_row = self.store.get_risk_check(str(prev.get("risk_id") or "")) or {}
        acct = risk_row.get("account_snapshot") or {}
        try:
            held_then = Decimal(str(acct["held_qty"]))
            taken_then = settings.parse_utc(acct["taken_utc"])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return f"the shares held when close {prev.get('order_ref')} was sent are not recorded; check by hand"
        expected = held_then
        for f in fills:
            if str(f.get("symbol") or "").upper() != sym:
                continue
            t = settings.parse_utc(f["fill_utc"])
            if taken_then < t <= taken:
                q = _bf_dec(f.get("filled_qty"))
                expected += -q if f.get("action") == "SELL" else q if f.get("action") == "BUY" else Decimal("0")
        held_now = _bf_held_qty(sym, snap)
        if held_now != expected:
            return (
                f"IBKR holds {held_now} {sym}, but {held_then} were held when close {prev.get('order_ref')} was sent and "
                f"the desk's fills since leave {expected}: a fill the desk did not record? check by hand"
            )
        return None

    def _send_one_backfill_close(
        self,
        row: dict,
        attempt: int,
        unmatched: dict[int, Decimal],
        unmatched_by_sym: dict[str, Decimal],
        snap: dict,
        now_utc: dt.datetime,
        planned: tuple[str, dt.date, dt.datetime],
        *,
        fills: list[dict],
        created: list[str],
    ) -> dict | None:
        """Create, record and submit one close order; caller holds self._exec_lock. None when nothing was sent.

        attempt: 1-based close attempt of the row (_bf_close_ids); planned: _bf_close_target(now_utc).
        fills: the parsed fills of this pass (hold-back check); created: order refs created in this pass (appended)."""
        row_id = int(row["id"])
        sym = str(row.get("symbol") or "").upper()
        research_id = str(row.get("research_id") or "").strip()
        if not sym or not research_id:
            self._bf_close_note(f"downtime exit {row_id} has no symbol or research_id; skipped", logging.WARNING)
            return None
        if release_guard.is_excluded(sym):
            self._bf_close_note(f"downtime exit {row_id}: symbol excluded by the release rule; skipped", logging.WARNING)
            return None
        order_ref, intent_key = _bf_close_ids(row_id, research_id, sym, attempt)
        existing = self.store.get_order(order_ref)
        if existing is not None:  # a lost row update: adopt the order, never create or send a second one
            if existing.get("intent_key") == intent_key:
                existing = self._bf_recover_stuck_close(existing, now_utc)
                self.store.update_downtime_exit(row_id, close_order_ref=order_ref, close_status=existing.get("status"))
            else:
                self._bf_close_note(f"downtime exit {row_id}: order ref {order_ref} belongs to another order; skipped", logging.WARNING)
            return None
        now_utc = self.clock()  # R40: a fresh reading per row (earlier rows may have waited on IBKR)
        fresh_plan = self._bf_close_target(now_utc)
        if fresh_plan is None or fresh_plan[:2] != planned[:2]:
            return None  # the session moved on while earlier rows were sent; the next pass plans again
        planned = fresh_plan
        why = self._bf_close_snapshot_block(snap, now_utc)
        if why:
            self._bf_close_note(f"{why}; retrying on the next poll")
            return None
        if attempt > 1:
            why = self._bf_close_retry_block(row_id, research_id, sym, attempt, snap, fills)
            if why:
                self._bf_close_note(f"downtime exit {row_id}: {why}; nothing sent", logging.WARNING, key=f"retry:{row_id}:{attempt}")
                return None

        left = unmatched.get(row_id)
        if left is None or left <= 0:
            return None
        why = self._bf_close_hold_reason(row, sym, fills, now_utc)
        if why:
            self._bf_close_note(f"downtime exit {row_id}: {why}; held back, check by hand", logging.WARNING)
            return None
        held = _bf_held_qty(sym, snap)
        if unmatched_by_sym.get(sym, left) > held:  # the history wants more sold than IBKR holds: an unrecorded sell?
            self._bf_close_note(
                f"downtime exit {row_id}: {sym} unmatched quantity exceeds the shares held; skipped, check by hand",
                logging.WARNING,
            )
            return None
        room = held - _bf_working_sell_qty(sym, self.store, snap)
        qty = int(min(left, room).to_integral_value(rounding=ROUND_DOWN)) if room > 0 else 0
        if qty < 1:
            return None
        if self.kill_switch_path.exists():
            self._bf_close_note(f"kill switch on ({self.kill_switch_path.name}); no close order sent", logging.WARNING)
            return None

        policy, session, session_end = planned
        if policy == "INTRADAY_LMT":  # R32: as risk.py's INTRADAY_LMT SELL (ref = bid, sized and limited at the limit)
            priced = self._bf_close_quote(row_id, sym, now_utc, session)
            if priced is None:
                return None
            quote, limit_price = priced
            ref_price: Decimal | None = quote.bid
            order_type, tif, sizing_price, quote_snap, target_session = "LMT", "DAY", limit_price, quote.to_dict(), None
            cancel_s = int((self.cfg.get("intraday") or {}).get("cancel_after_seconds", risk.INTRADAY_CANCEL_AFTER_S))
            cancel_after_utc: dt.datetime | None = now_utc + dt.timedelta(seconds=cancel_s)
            expires_utc = cancel_after_utc
        else:  # NEXT_SESSION_MOO
            ref_price = self._bf_close_ref_price(sym, now_utc)
            limit_price = None
            order_type, tif, quote_snap, target_session = "MKT", "OPG", None, session.isoformat()
            sizing_price = ref_price if ref_price is not None else Decimal("0")
            cancel_after_utc = None
            expires_utc = session_end  # the target session's MOO cutoff
        expected_acct = settings.configured_paper_account(self.cfg)
        vals = snap.get("values") or {}
        risk_row = {
            "risk_id": store_mod.new_id("risk"),
            "research_id": research_id,
            "event_id": f"ev_bf_close_{row_id}",  # backfill runs have no events row
            "intent_key": intent_key,
            "symbol": sym,
            "action": "SELL",
            "execution_policy": policy,
            "checked_utc": now_utc,
            "reasons": [BACKFILL_CLOSE_REASON],
            "ref_price": str(ref_price) if ref_price is not None else None,
            "limit_price": str(limit_price) if limit_price is not None else None,
            "quote_snapshot": quote_snap,
            # held_qty (R39): IBKR's shares at send, so a later retry can find a fill the desk never recorded
            "account_snapshot": {"account": snap.get("account"), "taken_utc": snap.get("taken_utc"), "held_qty": str(held)},
            "expires_utc": expires_utc,
        }
        res = self.store.reserve_and_create_order(
            risk_row=risk_row,
            intent_key=intent_key,
            order_ref=order_ref,
            account_masked=str(snap.get("account") or ibkr.mask(expected_acct)),
            port=ibkr.PAPER_PORT,
            symbol=sym,
            action="SELL",
            order_type=order_type,
            tif=tif,
            sizing_price=sizing_price,
            decision_ref_price=ref_price,
            limit_price=limit_price,
            nlv=_bf_dec(vals.get("NetLiquidation")),
            available_funds=_bf_dec(vals.get("AvailableFunds")),
            held_qty=held,
            broker_open_orders=snap.get("open_orders") or [],
            requested_size_pct=Decimal("0"),
            proposed_qty=qty,  # always >= 1 here: a falsy proposed_qty would mean "sell everything held"
            max_symbol_pct=int((self.cfg.get("llm") or {}).get("max_position_pct", 25)),
            max_total_buy_pct=int(llm.MAX_TOTAL_BUY_PCT),
            now_utc=now_utc,
            cancel_after_utc=cancel_after_utc,
            target_session_date=target_session,
            is_replay=False,
        )
        order = res.get("order")
        if not res.get("approved") or order is None:
            status = (res.get("risk") or {}).get("decision_status")
            self._bf_close_note(f"downtime exit {row_id}: close order not created ({status})", logging.WARNING)
            return None
        created.append(order_ref)
        try:
            self.store.update_downtime_exit(row_id, close_order_ref=order_ref, close_status=order["status"])
        except Exception:
            # Not sent, and the row does not name it: never submit an order the row cannot track. BLOCKED is true here
            # (submit_order was not called); if this write fails too, the next pass adopts the order and moves it to
            # PENDING_RECONCILE after the grace.
            logger.exception("backfill close %s: row write failed; order not sent", sym)
            try:
                self.store.update_order_state(
                    order_ref,
                    status="BLOCKED",
                    completed_utc=now_utc.isoformat(timespec="seconds"),
                    messages=["backfill close: row write failed before submit; not sent"],
                )
            except Exception:
                logger.exception("backfill close %s: BLOCKED write failed; the next pass recovers it", sym)
            return None
        logger.info(
            "backfill close %s qty=%s %s/%s limit=%s session=%s attempt=%d",
            sym, qty, order_type, tif, limit_price, session.isoformat(), attempt,
        )
        try:
            out = self.executor.submit_order(order, self.store)
        except BaseException as exc:
            # submit_order raised (or was interrupted): it may have placed the order first (ibkr.py re-raises when
            # its own PENDING_RECONCILE write fails). Never take it as unsent: PENDING_RECONCILE keeps the shares
            # reserved until reconcile finds it at IBKR or marks it RECONCILE_NOT_FOUND. Never re-sent.
            logger.exception("backfill close %s submit failed; reconcile decides, never re-sent", sym)
            try:
                cur = self.store.get_order(order_ref) or {}
                if cur.get("status") == "PENDING_SEND":
                    self.store.update_order_state(
                        order_ref,
                        status="PENDING_RECONCILE",
                        messages=[f"backfill close: submit raised {type(exc).__name__}; reconcile decides, not re-sent"],
                    )
                    cur = self.store.get_order(order_ref) or {}
                self.store.update_downtime_exit(row_id, close_status=cur.get("status") or order["status"])
            except Exception:
                logger.exception("backfill close %s: status write after the submit error failed; the next pass recovers it", sym)
            if not isinstance(exc, Exception):
                raise
            return None
        status = (out or {}).get("status") or (self.store.get_order(order_ref) or {}).get("status")
        self.store.update_downtime_exit(row_id, close_status=status)
        return {
            "row_id": row_id,
            "symbol": sym,
            "order_ref": order_ref,
            "quantity": qty,
            "session": session.isoformat(),
            "status": status,
        }

    def _bf_close_quote(self, row_id: int, sym: str, now_utc: dt.datetime, session: dt.date) -> tuple[Quote, Decimal] | None:
        """(quote, SELL limit price) for a regular-hours close, checked as risk.py's INTRADAY_LMT policy with the same
        [intraday] keys and defaults: available, not delayed, bid / ask / time present, no older than
        max_quote_age_seconds, spread <= max_spread_bps; limit = risk._limit_price("SELL", bid, ask, limit_slippage_bps).
        None (and one note per row per session) when the quote is not usable: nothing is sent, the next pass retries."""
        icfg = self.cfg.get("intraday") or {}
        max_spread = Decimal(str(icfg.get("max_spread_bps", risk.INTRADAY_MAX_SPREAD_BPS)))
        max_age = int(icfg.get("max_quote_age_seconds", risk.INTRADAY_MAX_QUOTE_AGE_S))
        slippage = int(icfg.get("limit_slippage_bps", risk.INTRADAY_LIMIT_SLIPPAGE_BPS))
        if self._bf_quotes_left <= 0:
            self._bf_close_note(
                f"{BACKFILL_CLOSE_MAX_QUOTES_PER_PASS} quote fetches used in this pass; the rest wait for the next pass",
                key=f"quote_budget:{session.isoformat()}",
            )
            return None
        self._bf_quotes_left -= 1
        why = None
        try:
            q = self.market_data.get_quote(sym, now_utc)
        except Exception as exc:
            q, why = None, f"quote fetch failed: {type(exc).__name__}"
        if q is not None:
            if not q.available or q.is_delayed or q.bid is None or q.ask is None or q.quote_utc is None:
                why = q.unavailable_reason or "no live quote"
            elif (now_utc - q.quote_utc).total_seconds() > max_age:
                why = f"quote older than {max_age} s"
            else:
                sp_bps = q.spread_bps()
                if sp_bps is None or sp_bps > max_spread:
                    why = f"spread above {max_spread} bps"
        if why is not None or q is None:
            self._bf_close_note(
                f"downtime exit {row_id}: no usable quote for {sym} ({why}); nothing sent, retrying on the next pass",
                key=f"quote:{row_id}:{session.isoformat()}",
            )
            return None
        return q, risk._limit_price("SELL", q.bid, q.ask, slippage)

    def _bf_close_ref_price(self, sym: str, now_utc: dt.datetime) -> Decimal | None:
        """Last daily close, kept on the risk row for the record only (an OPG market order carries no price)."""
        try:
            bars = self.market_data.get_daily_bars(sym, as_of_date=now_utc.astimezone(settings.NY).date())
        except Exception:
            return None
        if bars and bars[-1].c > 0:
            return Decimal(str(bars[-1].c))
        return None

    def refresh_daily_prices_once(self, symbols: list[str] | None = None, fetcher=None) -> dict:
        """Download any stale or missing daily bars up to latest closed XNYS session."""
        now_utc = self.clock()
        target = settings.latest_closed_session(now_utc)
        if self.market_data.daily_bars_override is not None and fetcher is None:
            return {"target": target.isoformat(), "skipped": True, "updated": [], "report": {}}
        targets = symbols or [e.symbol for e in self.cfg.get("etfs") or []]
        stale = [s for s in targets if not (have := data.load(s)) or have[-1].d < target]
        if not stale:
            return {"target": target.isoformat(), "skipped": False, "updated": [], "report": {}}
        hist_days = int(self.cfg.get("prices", {}).get("history_calendar_days", 420))
        rep = data.update_yfinance(stale, now_utc, hist_days, out=lambda *_a: None, fetcher=fetcher)
        if self.massive_client is not None:
            still_stale = [s for s in stale if rep.get(s, {}).get("status") != "downloaded"]
            if still_stale:
                m_rep = data.update(self.massive_client, still_stale, now_utc, hist_days, out=lambda *_a: None)
                rep.update(m_rep)
        updated = [s for s, info in rep.items() if info.get("status") == "downloaded"]
        if updated:
            try:
                analytics.universe_diagnostics(self.market_data, self.cfg, as_of_date=target)
            except Exception:
                pass
        return {"target": target.isoformat(), "skipped": False, "updated": updated, "report": rep}

    def reconcile_once(self) -> dict:
        if self.executor is None:
            return {"status": "NO_EXECUTOR"}
        res = self.executor.reconcile_orders(self.store)
        snap = self.refresh_holdings_snapshot(probe_writable=False)
        try:
            self._bf_after_reconcile(res, snap)
        except Exception:  # never let the backfill trigger break reconciliation
            logger.exception("downtime backfill: start after reconcile failed")
        return res

    def run_forever(self, *, once: bool = False, no_submit: bool = False, sleep_fn=time.sleep) -> None:
        wcfg = self.cfg.get("worker", {})
        rss_every = int(wcfg.get("rss_poll_seconds", 30))
        sec_every = int(self.cfg.get("news", {}).get("sec_edgar", {}).get("poll_seconds", 90))
        finnhub_every = int(self.cfg.get("news", {}).get("finnhub", {}).get("poll_seconds", 60))
        massive_every = int(wcfg.get("massive_news_poll_seconds", 120))
        macro_every = int(wcfg.get("macro_poll_seconds", 300))
        prices_every = int(wcfg.get("daily_prices_poll_seconds", 1800))
        kline_every = int(wcfg.get("kline_scan_seconds", 300))
        watch_every = int(wcfg.get("watch_poll_seconds", 60))
        mtf_every = int(self.cfg.get("mtf", {}).get("scan_interval_seconds", 300))
        reconcile_every = int(wcfg.get("reconcile_interval_seconds", 15))
        exits_every = int(wcfg.get("exits_poll_seconds", 20))
        stale_secs = agent.stale_cutoff_seconds(self.cfg)
        self._no_submit = bool(no_submit)  # §5.13 close orders follow the worker's --no-submit flag
        last_rss: float | None = None
        last_sec: float | None = None
        last_finnhub: float | None = None
        last_massive: float | None = None
        last_macro: float | None = None
        last_prices: float | None = None
        last_kline: float | None = None
        last_watch: float | None = None
        last_mtf: float | None = None
        last_rec: float | None = None
        last_exits: float | None = None
        last_recover: float | None = None
        workers = self.effective_concurrency()
        pool = (
            concurrent.futures.ThreadPoolExecutor(max_workers=workers)
            if (not once and workers > 1)
            else None
        )
        in_flight: dict[concurrent.futures.Future, dict] = {}
        logger.info(
            "worker started: pid=%s prompt=%s llm=%s concurrency=%s watch_cap=%s watch_poll=%ss executor=%s%s%s",
            os.getpid(),
            agent.PROMPT_VERSION,
            self.cfg.get("llm", {}).get("provider"),
            workers,
            watches.max_active_watches(self.cfg),
            watch_every,
            type(self.executor).__name__ if self.executor is not None else "none",
            " once" if once else "",
            " no-submit" if no_submit else "",
        )
        try:
            while True:
                if pool is not None and in_flight:
                    for fut in [f for f in list(in_flight) if f.done()]:
                        ev = in_flight.pop(fut)
                        try:
                            fut.result()
                        except Exception as exc:
                            err_msg = f"{type(exc).__name__}: {exc}"
                            logger.exception("Background worker task failed for event %s", ev["event_id"])
                            self.store.mark_event_status(ev["event_id"], "FAILED", self.clock(), error=err_msg)

                mono = time.monotonic()
                if last_recover is None or (mono - last_recover) >= 300 or once:
                    self.store.recover_stale_running_runs(self.clock(), stale_seconds=stale_secs)
                    last_recover = mono
                prices_updated: list[str] = []
                if last_prices is None or (mono - last_prices) >= prices_every or once:
                    pr = self.refresh_daily_prices_once()
                    prices_updated = list(pr.get("updated") or [])
                    last_prices = mono
                do_massive = last_massive is None or (mono - last_massive) >= massive_every or once
                if last_rss is None or (mono - last_rss) >= rss_every or once:
                    self.poll_news_once(include_massive=do_massive)
                    last_rss = mono
                    if do_massive:
                        last_massive = mono
                if last_sec is None or (mono - last_sec) >= sec_every or once:
                    self.poll_sec_edgar_once()
                    last_sec = mono
                if last_finnhub is None or (mono - last_finnhub) >= finnhub_every or once:
                    self.poll_finnhub_once()
                    last_finnhub = mono
                if last_macro is None or (mono - last_macro) >= macro_every or once:
                    self.poll_macro_once()
                    last_macro = mono
                if prices_updated or last_kline is None or (mono - last_kline) >= kline_every or once:
                    self.scan_kline_alerts_once()
                    last_kline = mono
                if last_mtf is None or (mono - last_mtf) >= mtf_every or once:
                    self.scan_mtf_setups_once()
                    last_mtf = mono
                if last_watch is None or (mono - last_watch) >= watch_every or once:
                    self.scan_kline_watches_once()
                    last_watch = mono
                if last_exits is None or (mono - last_exits) >= exits_every or once:
                    self.check_exits_once()
                    last_exits = mono
                max_pend_h = float(self.cfg.get("news", {}).get("max_pending_news_age_hours", 4))
                if max_pend_h > 0:
                    self.store.expire_stale_pending_news(self.clock(), max_age_hours=max_pend_h)
                if pool is not None:
                    while len(in_flight) < workers:
                        ev = self.store.claim_next_pending_event(self.clock())
                        if ev is None:
                            break
                        fut = pool.submit(self.process_event, ev, no_submit=no_submit)
                        in_flight[fut] = ev
                else:
                    self.process_pending_events(no_submit=no_submit)
                if last_rec is None or (mono - last_rec) >= reconcile_every or once:
                    self.reconcile_once()
                    last_rec = mono
                if once:
                    break
                sleep_fn(1.0)
        finally:
            logger.info("worker stopped")
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            self._bf_shutdown_pool()
