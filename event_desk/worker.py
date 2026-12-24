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
import socket
import sys
import threading
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

from event_desk import (
    agent,
    analytics,
    authz,
    backfill,
    backfill_rules,
    backfill_state,
    calendar,
    data,
    exit_incident,
    exits,
    ibkr,
    kline,
    lease,
    llm,
    macro,
    mtf,
    news,
    order_state,
    plan_update,
    risk,
    risk_review,
    settings,
    taxonomy,
    trigger_gate,
    watches,
)
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

logger = logging.getLogger(__name__)

# risk.py reject codes of an AI SELL that leave a SELL re-review marker on its exit incident (event_desk/exit_incident.py
# SELL_REVIEW_KEY); every other rejection of a SELL drops the marker.
SELL_REVIEW_RISK_CODES = {
    risk.REJECT_SPREAD_TOO_WIDE: exit_incident.SR_SPREAD_TOO_WIDE,
    risk.REJECT_QUOTE_STALE: exit_incident.SR_QUOTE_STALE,
    risk.REJECT_QUOTE_UNAVAILABLE: exit_incident.SR_QUOTE_UNAVAILABLE,
    risk.REJECT_QUOTE_NOT_LIVE: exit_incident.SR_QUOTE_UNAVAILABLE,
    risk.REJECT_PROPOSAL_EXPIRED: exit_incident.SR_PROPOSAL_EXPIRED,
}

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
SHUTDOWN_DRAIN_SECONDS = 60.0  # A1: how long shutdown waits for an in-flight submit before leaving the lease to expire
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


def _bf_close_ids(row_id: int, research_id: str, sym: str, attempt: int) -> tuple[str, str]:
    """(order ref, intent key) of close attempt `attempt` (1-based) of a downtime exit row."""
    ref, intent = f"desk:{research_id}:{sym}:SELL", f"backfill_close:{row_id}"
    if attempt > 1:
        ref, intent = f"{ref}:{attempt}", f"{intent}:{attempt}"
    return ref, intent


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
        lease_ttl_seconds: float | None = None,
        lease_renew_seconds: float | None = None,
        lease_name: str = lease.DEFAULT_NAME,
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
        wcfg = cfg.get("worker", {})
        self.lease_ttl_seconds = float(
            lease_ttl_seconds if lease_ttl_seconds is not None else wcfg.get("lease_ttl_seconds", 90.0)
        )
        self.lease_renew_seconds = float(
            lease_renew_seconds if lease_renew_seconds is not None else wcfg.get("lease_renew_seconds", 15.0)
        )
        self.lease_name = lease_name
        self.worker_instance_id = lease.new_instance_id()
        self.active_lease: lease.Lease | None = None
        # A2: the lease is renewed by a heartbeat thread through the shared DeskStore connection (under its lock); a LeaseLost
        # there closes the fence
        self._hb_thread: threading.Thread | None = None
        self._hb_stop = threading.Event()
        self._lease_lost_error: BaseException | None = None
        self._stopping = False  # A1: set on shutdown; no new event is claimed after it
        self._fallback_submit_lock = threading.RLock()  # executors without submit_lock() (test fakes)
        if isinstance(executor, ibkr.PaperExecutor):
            if executor._cfg is None and executor._cfg_getter is None:
                executor._cfg = cfg
                executor.max_drawdown_pct = int((cfg.get("execution") or {}).get("max_drawdown_pct", executor.max_drawdown_pct))
            if executor.baseline_path == ibkr.BASELINE and self.baseline_path != ibkr.BASELINE:
                executor.baseline_path = self.baseline_path
        self._exec_lock = threading.RLock()
        self._snap_lock = threading.RLock()
        self._last_holdings_snap: dict | None = None
        self._rss_http_state: dict[str, dict[str, str]] = {}
        self._sec_http_state: dict[str, dict[str, str]] = {}
        self._massive_cursor: int = 0
        self._finnhub_cursor: int = 0
        self._no_submit: bool = True
        # §5.2-§5.3 downtime backfill (ruling R27): a gap found at reconnect is stored as a PENDING downtime_outages
        # row; the next completed reconcile hands every PENDING row (this run's or a previous run's) to one thread
        self._bf_jobs: dict[str, concurrent.futures.Future] = {}
        self._bf_pool: concurrent.futures.ThreadPoolExecutor | None = None
        self._bf_peaks_stash: dict[str, dict] = {}  # outage id -> peaks read before a not-connected poll's exit check
        self._bf_peaks: dict[str, dict] = {}  # outage id -> pre-outage peaks of a detected gap, until handed over
        self._bf_waits = 0  # reconciles in a row that could not start the PENDING outages
        self._bf_notes: set[str] = set()  # backfill-trigger warnings already logged in this run
        self._bf_recovered = False  # RUNNING outages of a previous process set back to PENDING (first completed reconcile)
        self.exit_poll_failures = 0  # Phase 3: consecutive exit monitor polls that raised (the loop keeps running)
        self.exit_poll_last_error: str | None = None

    def acquire_lease(self) -> lease.Lease:
        if self.active_lease is not None:
            return self.active_lease
        acquired = self.store.acquire_worker_lease(
            worker_instance_id=self.worker_instance_id,
            ttl_seconds=self.lease_ttl_seconds,
            now_utc=self.clock(),
            pid=os.getpid(),
            host=socket.gethostname(),
            name=self.lease_name,
        )
        self.active_lease = acquired
        if self.executor is not None and hasattr(self.executor, "lease_checker"):
            self.executor.lease_checker = self.assert_lease_held
        if self.executor is not None and hasattr(self.executor, "lease_generation_getter"):
            self.executor.lease_generation_getter = self.current_lease_generation  # recorded on each reconcile run
        return acquired

    def wait_for_lease(self, *, sleep_fn=time.sleep, poll_seconds: float = 5.0) -> lease.Lease:
        """acquire_lease, but wait for a worker whose window was closed: it never released its lease, which then runs out
        after lease_ttl_seconds. A holder that renews the lease is alive: LeaseHeld at once, it is never taken over."""
        expires: str | None = None
        while True:
            try:
                return self.acquire_lease()
            except lease.LeaseHeld as exc:
                if expires is not None and exc.expires_utc != expires:
                    raise
                if expires is None:
                    logger.warning("the previous worker did not close cleanly; waiting for its lease to end at %s UTC", exc.expires_utc)
                expires = exc.expires_utc
            sleep_fn(poll_seconds)

    def current_lease_generation(self) -> int | None:
        held = self.active_lease
        return held.lease_generation if held is not None else None

    def assert_lease_held(self, now_utc: dt.datetime | None = None) -> None:
        held = self.active_lease  # read once: another thread may clear it at any moment
        if held is None:
            raise lease.LeaseLost("worker lease is not held")
        self.store.assert_worker_lease(held, now_utc=now_utc or self.clock())

    def renew_lease(self) -> lease.Lease:
        if self.active_lease is None:
            raise lease.LeaseLost("worker lease is not held")
        renewed = self.store.renew_worker_lease(
            self.active_lease,
            ttl_seconds=self.lease_ttl_seconds,
            now_utc=self.clock(),
        )
        self.active_lease = renewed
        return renewed

    def _submit_lock(self):
        """The lock the executor holds for a whole submit (first fence to the broker call)."""
        fn = getattr(self.executor, "submit_lock", None)
        return fn() if callable(fn) else self._fallback_submit_lock

    def start_lease_heartbeat(self) -> None:
        """A2: renew the lease every lease_renew_seconds from a dedicated daemon thread, through the shared DeskStore
        connection under its lock (no second writer connection: SQLite 3.45.3 WAL-reset advice is to keep writers few).

        The thread keeps its own copy of the Lease and never sets active_lease, so a renewal that lands after shutdown
        cleared active_lease cannot reopen the fence. A LeaseLost closes the fence (active_lease = None) for good; no
        automatic re-acquire."""
        held = self.active_lease
        if held is None:
            raise lease.LeaseLost("worker lease is not held")
        if self._hb_thread is not None and self._hb_thread.is_alive():
            return
        self._hb_stop.clear()
        self._lease_lost_error = None
        t = threading.Thread(target=self._lease_heartbeat_loop, args=(held,), name="desk-lease-heartbeat", daemon=True)
        self._hb_thread = t
        t.start()

    def _lease_heartbeat_loop(self, held: lease.Lease) -> None:
        # DeskStore serialises every use of its connection with an RLock (check_same_thread=False); its lock is only held
        # for SQL (bounded by busy_timeout 5 s per statement), never across broker/LLM/network calls, so a renewal waits
        # seconds at most, far below the TTL.
        while not self._hb_stop.wait(self.lease_renew_seconds):
            try:
                held = self.store.renew_worker_lease(held, ttl_seconds=self.lease_ttl_seconds, now_utc=self.clock())
            except lease.LeaseLost as exc:
                self._on_lease_lost(exc)
                return
            except Exception:  # sqlite busy etc.: retry at the next beat; the lease simply expires if it never succeeds
                logger.exception("worker lease renewal failed; retrying at the next heartbeat")

    def _on_lease_lost(self, exc: BaseException) -> None:
        self.active_lease = None  # the fence (assert_lease_held) refuses every submit from here on
        self._lease_lost_error = exc
        logger.error("worker lease LOST (%s: %s): submissions are refused and the worker stops", type(exc).__name__, exc)

    def stop_lease_heartbeat(self, timeout: float = 15.0) -> None:
        self._hb_stop.set()
        t, self._hb_thread = self._hb_thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                logger.error("worker lease heartbeat did not stop within %.0fs", timeout)

    def raise_if_lease_lost(self) -> None:
        """Raise LeaseLost when the heartbeat lost the lease (the main loop then exits non-zero)."""
        err = self._lease_lost_error
        if err is not None:
            raise lease.LeaseLost(f"worker lease lost: {err}") from err

    def release_lease(self, *, drain_timeout_s: float = SHUTDOWN_DRAIN_SECONDS) -> bool:
        """Fail-closed shutdown (A1). The executor's lease_checker is never cleared.

        1. active_lease = None: the fence refuses every submit that has not passed its final check;
        2. wait (up to drain_timeout_s) for the executor's submit lock, i.e. for a submit already past the final fence to
           finish; the heartbeat keeps the row alive meanwhile so no other worker starts during the drain;
        3. stop the heartbeat, then release the row. If the drain times out the row is not released: it expires by TTL."""
        cur = self.active_lease
        self.active_lease = None
        self._stopping = True
        lock = self._submit_lock()
        acquired = False
        try:
            acquired = lock.acquire(timeout=max(0.0, float(drain_timeout_s)))
            if not acquired:
                self.stop_lease_heartbeat()
                logger.error("an in-flight submit did not finish within %.0fs; the worker lease is left to expire by its TTL", drain_timeout_s)
                return False
            self.stop_lease_heartbeat()
            if cur is None:
                return False
            return self.store.release_worker_lease(cur, now_utc=self.clock())
        finally:
            # any BaseException (e.g. a second Ctrl+C during the drain) must not leave the heartbeat renewing a lease this
            # process no longer uses; stop_lease_heartbeat is idempotent
            try:
                self.stop_lease_heartbeat()
            finally:
                if acquired:
                    lock.release()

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
        scanned = no_bar_today = 0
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
                # Just after the open the newest 5m bar is still the previous session's: not a signal of today, and its
                # event would start the cooldown that holds back a real one.
                if settings.parse_utc(bar_utc).astimezone(settings.NY).date() != as_of_ny:
                    no_bar_today += 1
                    continue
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
        return {"scanned": scanned, "skipped": False, "events_created": created, "no_bar_today": no_bar_today}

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
            # As in scan_mtf_setups_once: just after the open the newest bar is still the previous session's, so the watch
            # waits for today's. A held fund (or unknown holdings) is never made to wait.
            if ev_res.get("triggered") and tf != "1d" and ev_res.get("bar_utc"):
                if settings.parse_utc(ev_res["bar_utc"]).astimezone(settings.NY).date() != as_of_ny:
                    held = self._held_symbols()
                    if held is not None and sym not in held:
                        continue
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

    def _held_symbols(self) -> set[str] | None:
        """Funds held by the broker or, in case its position list came back incomplete, by the desk's own records.
        None when the holdings are not known."""
        snap = self.refresh_holdings_snapshot(max_age_seconds=HEARTBEAT_SNAPSHOT_MAX_AGE_S)
        connected, _age = exits.snapshot_connected_and_age(snap, self.clock())
        qty = store_mod.snapshot_stk_quantities(snap) if connected else None
        if qty is None:
            return None
        held = {sym for sym, q in qty.items() if not isinstance(q, Decimal) or q != 0}  # an unreadable quantity counts as held
        return held | {str(e["symbol"]).upper() for e in self.store.list_position_epochs() if not e.get("closed_utc")}

    def skip_old_news_once(self) -> int:
        """Expire queued news older than [news] max_ai_news_age_minutes before the AI reads it, unless it names a held
        fund (user decision 2026-12-22). Missing or unusable setting = off. Unknown holdings or any error = nothing is
        skipped here (max_pending_news_age_hours still applies). The article stays in news_items, where the AI can find it."""
        raw = self.cfg.get("news", {}).get("max_ai_news_age_minutes", 0)
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not 0 < raw < float("inf"):
            return 0
        try:
            old = self.store.pending_old_news(self.clock(), raw)
            held = self._held_symbols() if old else None
            if held is None:
                return 0
            ids = [ev["event_id"] for ev in old if not held & {str(s).upper() for s in ev.get("symbols") or []}]
            n = self.store.expire_old_news(ids, self.clock()) if ids else 0
        except Exception:
            logger.warning("old-news filter failed; no news was skipped", exc_info=True)
            return 0
        if n:
            logger.info("old news skipped without an AI review: %d (older than %s min, no held fund)", n, raw)
        return n

    def gate_weak_triggers_once(self) -> int:
        """Hold weak triggers back for the next hourly review (trigger_gate.py). Unknown holdings or any error = nothing is
        held back, so the AI reads the event at once as before."""
        try:
            if trigger_gate.policy(self.cfg) is None:
                return 0
            events = self.store.pending_gate_candidates()
            held = self._held_symbols() if events else None
            if held is None:
                return 0
            official = {str(s).strip().lower() for s in self.cfg.get("llm", {}).get("high_impact_sources") or []}
            found = ((ev["event_id"], trigger_gate.gate_reason(ev, held, official)) for ev in events)
            reasons = {eid: why for eid, why in found if why}
            n = self.store.gate_events(reasons, self.clock()) if reasons else 0
        except Exception:
            logger.warning("trigger gate failed; no event was held back", exc_info=True)
            return 0
        if n:
            logger.info("held back for the hourly review: %d %s", n, dict(Counter(reasons.values())))
        return n

    def scan_scheduled_review_once(self) -> str | None:
        """Enqueue the hourly review when one is due and there is something to review. Returns its event id."""
        try:
            pol = trigger_gate.policy(self.cfg)
            now_utc = self.clock()
            cutoff = float(self.cfg.get("execution", {}).get("new_position_cutoff_minutes", 30))
            slot = trigger_gate.due_slot(pol, now_utc, cutoff) if pol else None
            key = f"review:{slot}"
            if slot is None or self.store.has_event_key(key):
                return None
            since = now_utc - trigger_gate.MAX_SIGNAL_AGE
            last = self.store.last_scheduled_review_utc()
            gated = self.store.gated_events_since(max(since, last) if last else since)
            shown = trigger_gate.digest(gated, now_utc, pol["digest_items"], pol["digest_age"])
            held = sorted(self._held_symbols() or ())
            if not shown["items"] and not held:
                return None
            symbols = trigger_gate.review_symbols(held, shown["mentions"], [e.symbol for e in self.cfg.get("etfs") or []])
            event_id = self.store.ingest_scheduled_review(
                dedupe_key=key,
                symbols=symbols,
                headline=f"[定時總覽 {slot} ET] {len(shown['items']) + shown['not_shown']} 則待審訊號，持倉 {len(held)} 檔",
                payload={"slot_et": slot, "held": held, "digest": shown},
                now_utc=now_utc,
                market_session=self._current_session(now_utc),
            )
        except Exception:
            logger.warning("hourly review could not be queued", exc_info=True)
            return None
        if event_id:
            logger.info("hourly review %s queued: %d items, held=%s -> event %s", slot, len(shown["items"]), held, event_id)
        return event_id

    def _note_lease_lost(self, exc: BaseException) -> None:
        """G3: a LeaseLost seen on ANY thread (e.g. the submit fence inside a research pool thread) sets the same
        lost-lease state the heartbeat sets, so raise_if_lease_lost stops the loop and no further event is claimed."""
        if self._lease_lost_error is None:
            self._on_lease_lost(exc)

    def process_event(self, event: dict, *, no_submit: bool = False, probe_writable: bool = False) -> dict:
        ctx: dict = {"research_id": None, "attempted": set()}
        try:
            return self._process_event_impl(event, no_submit=no_submit, probe_writable=probe_writable, ctx=ctx)
        except lease.LeaseLost as exc:
            self._note_lease_lost(exc)  # G3; rows are left for startup recovery / reconcile
            raise
        except Exception as exc:
            self._end_unattempted_rows(ctx, exc)  # G4
            self._exit_incident_failed(event, ctx, exc)  # Phase 3: back to TRIGGERED, never left UNDER_REVIEW
            raise

    def _end_unattempted_rows(self, ctx: dict, exc: BaseException) -> None:
        """G4: process_event is exiting by an exception (not LeaseLost). Rows of this research that were never passed
        to submit_order were certainly not transmitted; end them BLOCKED (terminal, reservation released) if they are
        still PENDING_SEND, under the executor's submit lock. Rows passed to submit_order are never touched here.
        Never masks the original exception."""
        research_id = ctx.get("research_id")
        if not research_id:
            return
        attempted = ctx.get("attempted") or set()
        msg = f"研究處理中斷，未送出 ({type(exc).__name__}: {str(exc)[:160]})；標記 BLOCKED 並釋放預留"
        try:
            with self._submit_lock():
                for row in self.store.list_orders(statuses=("PENDING_SEND",), limit=100000):
                    ref = row.get("order_ref")
                    if row.get("research_id") != research_id or not ref or ref in attempted:
                        continue
                    current = self.store.get_order(ref)
                    if current is not None and current.get("status") == "PENDING_SEND":
                        self.store.update_order_state(
                            ref, status="BLOCKED", completed_utc=self.clock().isoformat(timespec="seconds"), messages=[msg]
                        )
                        logger.warning("order %s never attempted (research %s aborted): BLOCKED", ref, research_id)
        except Exception:
            logger.exception("could not end unattempted rows of research %s", research_id)

    def _process_event_impl(self, event: dict, *, no_submit: bool, probe_writable: bool, ctx: dict) -> dict:
        event_id = event["event_id"]
        t_start = time.monotonic()
        self._exit_incident_claimed(event)  # Phase 3: POSITION_EXIT event claimed -> UNDER_REVIEW
        is_replay = bool(event.get("replay_mode"))
        pre_ttl = 0.0 if probe_writable else float(self.cfg.get("worker", {}).get("holdings_cache_seconds", 15))
        snap = self.refresh_holdings_snapshot(probe_writable=probe_writable, max_age_seconds=pre_ttl)

        review_factory = None  # injected callers (tests) are reused for the risk review; never build a real one for them
        if self.llm_caller is not self._default_caller:
            caller = self.llm_caller
        else:
            route_args = {
                "trigger_type": str(event.get("event_type") or ""),
                "market_session": str(event.get("market_session") or ""),
                "trigger_source": str(event.get("source") or ""),
            }
            routed_model = llm.select_model(self.cfg, **route_args, exit_reason=llm.exit_reason_of(event))
            # the BUY risk review keeps the model routed without the time-exit key (a time exit never moves it to Opus)
            review_model = llm.select_model(self.cfg, **route_args)
            # a failing time-exit model is retried once with that same model on the same provider (no-op when equal)
            caller = llm.make_caller(
                self.cfg, model_override=routed_model or None, retry_model=review_model or None, failover_classes=llm.RESEARCH_FAILOVER
            )

            def review_factory(timeout_s: int, _model=review_model):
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
        ctx["research_id"] = research.get("research_id")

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
            intents_by_ref = risk_out.get("intents_by_ref") or {}
            if not is_replay and not no_submit and self.executor is not None:
                for order_req in risk_out["orders"]:
                    intent = intents_by_ref.get(order_req["order_ref"])
                    if intent is None:
                        self.store.update_order_state(
                            order_req["order_ref"],
                            status="BLOCKED",
                            completed_utc=now_utc.isoformat(timespec="seconds"),
                            messages=["missing AuthorizedTradeIntent; order blocked"],
                        )
                        continue
                    ctx["attempted"].add(order_req["order_ref"])  # G4: from here on this row is never touched on abort
                    try:
                        res = self.executor.submit_order(intent, self.store)
                    except authz.AuthorizationError as exc:
                        # A6: this order is refused; mark it (if still PENDING_SEND) and go on with the next one
                        self._block_refused_order(order_req["order_ref"], exc)
                        continue
                    except lease.LeaseLost:
                        # A6: nothing more may be sent; this and later rows stay for startup recovery / reconcile
                        logger.error("worker lease lost while submitting %s: remaining orders left for recovery", order_req["order_ref"])
                        raise
                    except Exception:
                        # broker/socket error: PaperExecutor already ended an unsent row BLOCKED (reservation released) or
                        # a possibly sent one PENDING_RECONCILE; the row is not touched here (it may have reached the broker).
                        # The next approved order in this research is still attempted.
                        logger.exception("submit of %s failed; going on with the next order", order_req["order_ref"])
                        continue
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

        try:  # a plan update from an AI HOLD on a time exit, read before the incident outcome; never fails the event
            plan_res = self._apply_plan_update(event, research, is_replay=is_replay, no_submit=no_submit)
            ctx["plan_update_holding_accepted"] = bool(plan_res and plan_res.get("holding_updated") is True)
        except Exception:
            logger.exception("plan update of %s not recorded", event_id)
        try:  # Phase 3: the incident outcome is recorded before the event leaves PROCESSING
            self._exit_incident_outcome(event, research, risk_out, snap, ctx)
        except Exception:
            logger.exception("exit incident outcome of %s not recorded", event_id)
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

    def _block_refused_order(self, order_ref: str, exc: authz.AuthorizationError) -> None:
        """BLOCKED (terminal, reservation released) only when the row is still PENDING_SEND; any other status is kept."""
        with self._submit_lock():
            row = self.store.get_order(order_ref)
            if row is not None and row.get("status") == "PENDING_SEND":
                self.store.update_order_state(
                    order_ref,
                    status="BLOCKED",
                    completed_utc=self.clock().isoformat(timespec="seconds"),
                    messages=[f"{exc.code}: {exc.message}"],
                )
        logger.warning("order %s refused before broker: %s", order_ref, exc)

    def process_pending_events(
        self,
        *,
        no_submit: bool = False,
        limit: int = 20,
        max_workers: int | None = None,
    ) -> list[dict]:
        self.raise_if_lease_lost()
        if self._stopping:
            return []
        workers = self.effective_concurrency(max_workers)
        gen = self.active_lease.lease_generation if self.active_lease is not None else None
        if workers <= 1:
            processed: list[dict] = []
            for _ in range(limit):
                if self._stopping or self._lease_lost_error is not None:
                    break
                ev = self.store.claim_next_pending_event(
                    self.clock(),
                    worker_instance_id=self.worker_instance_id if self.active_lease is not None else None,
                    lease_generation=gen,
                )
                if ev is None:
                    break
                processed.append(self.process_event(ev, no_submit=no_submit))
            return processed

        processed = []
        claimed = 0
        in_flight: dict[concurrent.futures.Future, dict] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            while True:
                while claimed < limit and len(in_flight) < workers and not self._stopping and self._lease_lost_error is None:
                    ev = self.store.claim_next_pending_event(
                        self.clock(),
                        worker_instance_id=self.worker_instance_id if self.active_lease is not None else None,
                        lease_generation=gen,
                    )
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
                        if isinstance(exc, lease.LeaseLost):
                            self._note_lease_lost(exc)  # G3: stop claiming further events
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
        try:
            self.sync_exit_incidents(snap)
        except Exception:
            logger.exception("exit incident outcome sync failed")
        try:
            result = exits.check_position_exits(
                holdings_snapshot=snap,
                store=self.store,
                market_data=self.market_data,
                cfg=self.cfg,
                now_utc=now_utc,
                is_replay=False,
                guards=self.exit_guards(snap),
            )
            self.exit_poll_failures = 0
            self.exit_poll_last_error = None
            health = {"ok": True, "consecutive_failures": 0, "last_ok_utc": now_utc.isoformat(timespec="seconds")}
        except lease.LeaseLost:
            raise
        except Exception as exc:  # Phase 3: one failed poll never stops the worker; the next poll evaluates again
            self.exit_poll_failures += 1
            self.exit_poll_last_error = f"{type(exc).__name__}: {str(exc)[:200]}"
            logger.error("exit monitor poll failed (%d consecutive): %s", self.exit_poll_failures, self.exit_poll_last_error, exc_info=True)
            result = []
            health = {
                "ok": False,
                "consecutive_failures": self.exit_poll_failures,
                "last_error": self.exit_poll_last_error,
                "last_failure_utc": now_utc.isoformat(timespec="seconds"),
            }
        try:  # read-only API view of the monitor's health
            self.store.set_exit_monitor_health(health, now_utc)
        except Exception:
            logger.exception("exit monitor health not recorded")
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

    # ------------------------------------------------------------------ Phase 3: exit incidents (moved only under the lease)
    def _holds_lease(self) -> bool:
        if self.active_lease is None or self._lease_lost_error is not None:
            return False
        try:
            self.assert_lease_held()
            return True
        except Exception:
            return False

    def _incident_cfg(self):
        return exits.incident_config(self.cfg)

    def exit_guards(self, snap: dict | None) -> dict:
        """Facts the re-drive bounds need: kill switch, drawdown halt (read-only check) and this worker's lease."""
        try:
            kill: bool | None = bool(self.kill_switch_path.exists())
        except OSError:
            kill = None  # unknown: re-drives are refused, first-time exits are not affected
        max_dd = (self.cfg.get("execution") or {}).get("max_drawdown_pct", 30)
        return {
            "kill_switch": kill,
            "drawdown_halt": exits.drawdown_halted(snap, max_dd, self.baseline_path),
            "lease_held": self._holds_lease(),
        }

    def _non_counting_cause(self, snap: dict | None) -> str | None:
        """A failed exit attempt caused by the kill switch, a drawdown halt, a disconnected snapshot or a missing lease
        is not counted as an attempt (Phase 3 section A)."""
        g = self.exit_guards(snap)
        if g["kill_switch"] is not False:
            return exit_incident.CAUSE_KILL_SWITCH
        if not g["lease_held"]:
            return exit_incident.CAUSE_NO_LEASE
        connected, _age = exits.snapshot_connected_and_age(snap, self.clock())
        if not connected:
            return exit_incident.CAUSE_DISCONNECTED
        if g["drawdown_halt"]:
            return exit_incident.CAUSE_DRAWDOWN_HALT
        return None

    @staticmethod
    def _exit_incident_of(event: dict | None) -> str | None:
        if not isinstance(event, dict) or event.get("event_type") != "POSITION_EXIT":
            return None
        payload = event.get("payload") or {}
        if payload.get("redo_of_event_id"):
            return None  # a manual redo (copied payload) never moves an incident; only the monitor's drives do
        iid = payload.get("incident_id")
        return str(iid) if iid else None

    def _move_incident(self, incident_id: str | None, ev, **kw):
        if not incident_id or not self._holds_lease():
            return None
        try:
            return self.store.apply_exit_incident_event(incident_id, ev, self.clock(), self._incident_cfg(), **kw)
        except Exception:
            logger.exception("exit incident %s: %s not recorded", incident_id, getattr(ev, "kind", ev))
            return None

    def _exit_incident_claimed(self, event: dict) -> None:
        iid = self._exit_incident_of(event)
        if iid:
            self._move_incident(iid, exit_incident.IncidentEvent(exit_incident.EV_CLAIMED), last_event_id=str(event.get("event_id") or ""))

    def _exit_incident_outcome(self, event: dict, research: dict, risk_out: dict, snap: dict | None, ctx: dict) -> None:
        """Map the research / risk result of a POSITION_EXIT event to its incident (read from the normal SELL / HOLD
        decision output only). A SELL order row -> ORDER_WORKING; HOLD -> HOLD_REASSESS; anything else -> back to
        TRIGGERED (attempt counted unless kill switch, drawdown halt, disconnected snapshot or missing lease)."""
        iid = self._exit_incident_of(event)
        if not iid:
            return
        ctx["incident_outcome_done"] = True
        payload = event.get("payload") or {}
        sym = str(payload.get("symbol") or (event.get("symbols") or [""])[0] or "").upper()
        inc = self.store.get_exit_incident(iid)
        if inc is None or inc["state"] == exit_incident.RESOLVED:
            return

        def _order_sym_act(o: dict) -> tuple[str, str]:
            parts = str(o.get("order_ref") or "").split(":")
            s = str(o.get("symbol") or (parts[2] if len(parts) > 3 else "")).upper()
            a = str(o.get("action") or (parts[3] if len(parts) > 3 else "")).upper()
            return s, a

        sells = [o for o in risk_out.get("orders") or [] if _order_sym_act(o) == (sym, "SELL")]
        if sells:
            ref = str(sells[0].get("order_ref") or "")
            self._move_incident(iid, exit_incident.IncidentEvent(exit_incident.EV_SELL_ORDER_CREATED), last_order_ref=ref)
            self.sync_exit_incidents(only=iid)
            return
        if inc["state"] in (exit_incident.ORDER_WORKING, exit_incident.PARTIALLY_FILLED):
            logger.info("exit incident %s: a SELL is still working; outcome of %s not applied", iid, event.get("event_id"))
            return
        acts = {str(d.get("action") or "").upper() for d in research.get("decisions") or [] if str(d.get("symbol") or "").upper() == sym}
        if research.get("status") != "OK":
            ev = exit_incident.IncidentEvent(
                exit_incident.EV_ATTEMPT_FAILED, cause=self._non_counting_cause(snap) or exit_incident.CAUSE_RESEARCH_FAILED
            )
        elif "SELL" in acts:
            non_counting = self._non_counting_cause(snap)
            cause = non_counting or exit_incident.CAUSE_RISK_REJECTED
            # an AI SELL not executed: a retryable risk rejection sets the SELL re-review marker, any other drops it
            review = self._sell_review_from_risk(event, research, risk_out, sym) if non_counting is None else None
            ev = exit_incident.IncidentEvent(exit_incident.EV_ATTEMPT_FAILED, cause=cause, sell_review=review, clear_sell_review=review is None)
        elif "HOLD" in acts:
            # a HOLD that carried an accepted holding-period update is not counted in `holds` (the time reason it
            # answered is no longer true; it must not escalate the incident)
            ev = exit_incident.IncidentEvent(exit_incident.EV_RESEARCH_HOLD, plan_updated=ctx.get("plan_update_holding_accepted") is True)
        else:  # neither SELL nor HOLD for the symbol
            ev = exit_incident.IncidentEvent(exit_incident.EV_ATTEMPT_FAILED, cause=exit_incident.CAUSE_RESEARCH_FAILED)
        self._move_incident(iid, ev)

    def _sell_review_from_risk(self, event: dict, research: dict, risk_out: dict, sym: str) -> dict | None:
        """The SELL re-review facts when EVERY rejected SELL risk check of ``sym`` in this run carries an allowlisted
        structured code (SELL_REVIEW_RISK_CODES); None otherwise (no check, an uncoded or a non-retryable rejection)."""
        checks = [
            rk
            for rk in (risk_out.get("risk_checks") or [])
            if str(rk.get("symbol") or "").upper() == sym and str(rk.get("action") or "").upper() == "SELL" and not rk.get("approved")
        ]
        if not checks or any(rk.get("reject_code") not in SELL_REVIEW_RISK_CODES for rk in checks):
            return None
        last = checks[-1]
        return {
            "previous_exit_reason": llm.exit_reason_of(event),
            "execution_failure": SELL_REVIEW_RISK_CODES[last["reject_code"]],
            "execution_detail": str(last.get("reject_detail") or last["reject_code"]),
            "previous_research_id": research.get("research_id"),
            "previous_decision_utc": research.get("completed_utc") or research.get("started_utc"),
            "failed_utc": self.clock(),  # the rejection is this run's: its NY date is the marker's session
        }

    def _sell_review_from_order(self, inc: dict, order: dict) -> dict | None:
        """The SELL re-review facts of a desk SELL that ended CANCELLED / EXPIRED by the desk's own TTL cancel with
        nothing filled; None for anything else (manual / broker cancel, RECONCILE_NOT_FOUND, REJECTED, BLOCKED, any fill,
        a status still pending). The previous exit reason is that of the event the order's own research answered (never
        the incident's latest event, which a later drive may have replaced); the marker's session is the NY date the
        order ended, not the date this outcome is delivered. Anything unreadable: None."""
        if str(order.get("action") or "").upper() != "SELL" or str(order.get("status") or "") not in exit_incident.SELL_REVIEW_ORDER_STATUSES:
            return None
        if order.get("cancel_reason") != ibkr.CANCEL_REASON_EXPIRED:
            return None
        filled = order.get("filled_qty")
        if not isinstance(filled, int) or isinstance(filled, bool) or filled != 0:
            return None  # unknown or any fill: no marker (never raises, so the ORDER_ENDED itself is always delivered)
        ended = order.get("terminal_confirmed_utc") or order.get("completed_utc")
        if not ended or not order.get("research_id"):
            return None
        try:
            detail = self.store.get_research_detail(str(order["research_id"]))
        except Exception:
            logger.exception("exit incident %s: research of %s unreadable; no SELL re-review", inc.get("incident_id"), order.get("order_ref"))
            return None
        ev = (detail or {}).get("event")
        if not isinstance(ev, dict) or ev.get("event_type") != "POSITION_EXIT":
            return None
        reason = llm.exit_reason_of(ev)
        if not reason:
            return None
        return {
            "previous_exit_reason": reason,
            "execution_failure": exit_incident.SR_ORDER_EXPIRED_UNFILLED,
            "execution_detail": "order expired unfilled",
            "previous_research_id": order.get("research_id"),
            "previous_decision_utc": (detail or {}).get("completed_utc") or order.get("created_utc"),
            "failed_utc": ended,
        }

    # ------------------------------------------------------------------ plan update from an AI HOLD on a time exit
    def _plan_update_ignored(self, sym: str, event: dict, why: str) -> dict:
        logger.info("plan update of %s from %s ignored (the HOLD itself stands): %s", sym, event.get("event_id"), why)
        return {"accepted": False, "holding_updated": False, "ignored": why}

    def _plan_update_binding(self, event: dict, sym: str) -> tuple[dict | None, str | None]:
        """(incident, None) when a plan update may bind to the exit incident that triggered this review, else (None, why).
        One fail-closed rule (W1): ALL of (a) the event payload names an incident_id (every monitor drive carries one; the
        per-day fallback events and manual redos do not) and that incident can be read, for this symbol; (b) it is still
        open (not RESOLVED); (c) its epoch_id is known and equals the symbol's current open epoch; (d) no price exit reason
        (STOP_LOSS / TRAILING_STOP / TAKE_PROFIT) is in the event's own payload nor recorded on the incident for today's
        New York date; (e) the event was created strictly after the symbol was last flat (store.last_flat_utc). There is
        no fallback to another incident; any read error refuses."""
        payload = event.get("payload") or {}
        own = {str(c).upper() for c in [payload.get("reason_code"), *(payload.get("reason_codes") or [])] if c}
        hit = sorted(own & plan_update.PRICE_REASONS)
        if hit:
            return None, f"a price exit reason is true in the event itself: {hit}"
        iid = self._exit_incident_of(event)
        if not iid:
            return None, "the event names no exit incident (not a monitor drive)"
        try:
            inc = self.store.get_exit_incident(iid)
        except Exception as exc:
            return None, f"the exit incident {iid} cannot be read ({type(exc).__name__})"
        if not isinstance(inc, dict) or str(inc.get("symbol") or "").upper() != sym:
            return None, f"the exit incident {iid} cannot be read for {sym}"
        if inc.get("state") not in exit_incident.OPEN_STATES:
            return None, f"the exit incident {iid} is {inc.get('state')}, not open"
        try:
            cur = self.store.current_epoch(sym)
        except Exception as exc:
            return None, f"the open position epoch cannot be read ({type(exc).__name__})"
        cur_id = (cur or {}).get("epoch_id")
        if not inc.get("epoch_id") or inc.get("epoch_id") != cur_id:
            return None, f"the exit incident's epoch {inc.get('epoch_id')} is not the open epoch {cur_id}"
        today = self.clock().astimezone(settings.NY).date().isoformat()
        recorded = (inc.get("reasons_by_date") or {}).get(today) or []
        hit = sorted({str(r).upper() for r in recorded} & plan_update.PRICE_REASONS)
        if hit:
            return None, f"a price exit reason is recorded today ({today}) on the exit incident: {hit}"
        try:
            flat = self.store.last_flat_utc(sym)
        except Exception as exc:
            return None, f"the last flat time cannot be read ({type(exc).__name__})"
        if flat is not None:
            try:
                created = settings.parse_utc(event.get("created_utc"))
            except (TypeError, ValueError):
                created = None
            if created is None or created <= flat:
                return None, f"the event ({event.get('created_utc')}) is not later than {sym} was last flat ({flat.isoformat()})"
        return inc, None

    def _apply_plan_update(self, event: dict, research: dict, *, is_replay: bool, no_submit: bool) -> dict | None:
        """Read the explicit plan fields (new_holding_days / new_stop_pct; never holding_days / stop_pct) of an AI HOLD on a
        time exit (user decision 2026-12-18; event_desk/plan_update.py). Bound to the exit incident that triggered the
        review (_plan_update_binding: incident named in the payload, open, of the current epoch, no price reason today,
        event newer than the last flat); a holding update must leave the time reason no longer due.

        Only when ALL hold: a POSITION_EXIT event whose reason_code (and every reason_codes entry of a re-drive) is EOD_EXIT
        or TIME_STOP; the research is OK and its final (validated, grounded, reviewed) decision for the event's own symbol
        is a HOLD that was not a converted BUY (no blocked_reason / risk_review); not a replay, a downtime backfill, a
        manual redo or a --no-submit step; this worker holds the lease; the latest stored holdings snapshot is a fresh
        CONNECTED ibkr_paper one showing the symbol held; the entry is the one the trigger named. Then plan_update.evaluate
        checks the bounds and the store writes the row in one transaction (UNIQUE research_id + symbol, so a retried
        run writes once). Anything else is ignored and logged; it is never an error and the HOLD itself stands.

        A plan update never creates, sizes, cancels or changes an order and never touches risk limits, the kill switch,
        the reconciliation lock or the submit gate; it only changes when the exit monitor next asks (time rule) and how
        tight the stop is (it can only tighten). Returns None when the HOLD carried no plan fields."""
        if not isinstance(event, dict):
            return None
        decisions = [d for d in (research or {}).get("decisions") or [] if isinstance(d, dict)]
        if event.get("event_type") != "POSITION_EXIT":
            asked = sorted(
                {
                    str(d.get("symbol") or "").upper()
                    for d in decisions
                    if str(d.get("action") or "").upper() == "HOLD" and plan_update.requested_in(d)
                }
            )
            if asked:
                logger.info(
                    "plan fields of HOLD %s in %s ignored: a plan update is read only on an EOD_EXIT / TIME_STOP review",
                    ",".join(asked),
                    event.get("event_id"),
                )
            return None
        payload = event.get("payload") or {}
        sym = str(payload.get("symbol") or (event.get("symbols") or [""])[0] or "").upper()
        own = [d for d in decisions if str(d.get("symbol") or "").upper() == sym]
        for d in decisions:
            dsym = str(d.get("symbol") or "").upper()
            if dsym != sym and str(d.get("action") or "").upper() == "HOLD" and plan_update.requested_in(d):
                self._plan_update_ignored(dsym, event, f"a plan update is read only for the event's own symbol {sym}")
        dec = own[0] if own else None
        if dec is None or not plan_update.requested_in(dec):
            return None  # a plain HOLD (no new_holding_days / new_stop_pct): its holding_days / stop_pct are never a plan
        action = str(dec.get("action") or "").upper()
        if action != "HOLD":
            return self._plan_update_ignored(sym, event, f"the decision is {action}, not HOLD")
        if dec.get("blocked_reason") or dec.get("risk_review"):
            return self._plan_update_ignored(sym, event, "the HOLD is a blocked BUY, not an AI HOLD")
        reason = str(payload.get("reason_code") or "").upper()
        codes = [str(c).upper() for c in (payload.get("reason_codes") or [reason])]
        if reason not in plan_update.TIME_REASONS or any(c not in plan_update.TIME_REASONS for c in codes):
            return self._plan_update_ignored(sym, event, f"the trigger {codes} is not a time exit (EOD_EXIT / TIME_STOP) only")
        if is_replay or event.get("replay_mode"):
            return self._plan_update_ignored(sym, event, "replay")
        if event.get("source") == store_mod.BACKFILL_TRIGGER_SOURCE or str(event.get("event_id") or "").startswith("ev_bf_"):
            return self._plan_update_ignored(sym, event, "downtime backfill")
        if payload.get("redo_of_event_id"):
            return self._plan_update_ignored(sym, event, "manual redo")
        if no_submit:
            return self._plan_update_ignored(sym, event, "--no-submit step")
        if research.get("status") != "OK":
            return self._plan_update_ignored(sym, event, f"research status {research.get('status')}")
        if not self._holds_lease():
            return self._plan_update_ignored(sym, event, "this worker does not hold the lease")
        inc, bind_why = self._plan_update_binding(event, sym)
        if inc is None:  # W1 / R4: not bound to an open incident of this epoch, or a price exit is true; the HOLD is counted
            return self._plan_update_ignored(sym, event, bind_why or "not bound to an exit incident")
        etf = {e.symbol: e for e in self.cfg.get("etfs") or []}.get(sym)
        if etf is None:
            return self._plan_update_ignored(sym, event, "symbol outside the configured universe")
        now = self.clock()
        icfg = self._incident_cfg()
        latest = self.store.latest_holdings_snapshot()
        taken = store_mod.snapshot_taken_if_fresh(latest, now, icfg.snapshot_max_age_seconds)
        held = (store_mod.snapshot_stk_quantities(latest) or {}).get(sym) if taken is not None else None
        if not isinstance(held, Decimal) or held <= 0:
            return self._plan_update_ignored(sym, event, "the latest fresh CONNECTED snapshot does not show the symbol held")
        entry = exits._latest_entry_for_symbol(self.store, sym)
        if (payload.get("entry_order_ref") or None) != ((entry or {}).get("order_ref") or None):
            return self._plan_update_ignored(sym, event, "the position's entry changed since the trigger")
        pos = next(
            (
                p
                for p in (latest or {}).get("positions") or []
                if str(p.get("symbol") or "").upper() == sym and p.get("sec_type") in (None, "", "STK")
            ),
            None,
        )
        avg_cost_raw = (pos or {}).get("avg_cost") or (entry["entry_price"] if entry else None)
        avg_cost = Decimal(str(avg_cost_raw)) if avg_cost_raw is not None else Decimal("0")
        limits, _errors = plan_update.load_limits(self.cfg.get("profitability"))
        default_stop, _tp, inverse_cap = exits._exit_params(self.cfg)
        eff = exits.effective_plan(
            store=self.store, symbol=sym, entry=entry, avg_cost=avg_cost, default_stop=default_stop, side=etf.side, inverse_cap_days=inverse_cap
        )
        # the write check (CAP / PLAN_CHANGED) and the cap count run over every row of the entry key (raw), so a stale
        # row of an older epoch still counts and never makes the expected id differ from what the store checks
        raw_count, raw_max_id = self.store.plan_update_write_basis(sym, eff["entry_key"])
        anchor = calendar.next_trading_day(now.astimezone(settings.NY).date(), inclusive=True)
        decision = plan_update.evaluate(
            reason_code=reason,
            raw_holding_days=dec.get(plan_update.FIELD_HOLDING_DAYS),
            raw_stop_pct=dec.get(plan_update.FIELD_STOP_PCT),
            current_stop_pct=eff["stop_pct"],
            accepted_so_far=raw_count,
            limits=limits,
            current_last_day=eff["last_day"],
            # R2 / R3: the effective last planned day the new holding period gives, any earlier cap kept
            last_day_for=lambda n: exits.time_rule(entry, etf.side, inverse_cap, anchor, n)[2],
            anchor_day=anchor,
        )
        for why in decision.refusals:
            logger.warning("plan update of %s from %s: %s", sym, research.get("research_id"), why)
        if not decision.accepted:
            return {"accepted": False, "holding_updated": False, "refusals": list(decision.refusals)}
        row = {
            "symbol": sym,
            "entry_key": eff["entry_key"],
            "epoch_id": inc["epoch_id"],  # the bound incident's epoch (= the open epoch, checked above)
            "research_id": str(research.get("research_id") or ""),
            "event_id": str(event.get("event_id") or ""),
            "reason_code": reason,
            "anchor_ny_date": anchor.isoformat(),
            "holding_days": decision.holding_days,
            "stop_pct": decision.stop_pct,
            "prev_holding_days": eff["max_days"],
            "prev_stop_pct": eff["stop_pct"],
            "created_utc": now,
        }
        if not row["research_id"]:
            return self._plan_update_ignored(sym, event, "research has no id")
        res = self.store.record_plan_update(row, max_updates=limits.max_updates, expected_latest_id=raw_max_id)
        if not res.get("written"):
            return self._plan_update_ignored(sym, event, f"not written ({res.get('reason')})")
        logger.warning(
            "plan update of %s accepted from %s (%s): holding_days %s from %s, stop_pct %s (was %s / %s)",
            sym,
            row["research_id"],
            reason,
            decision.holding_days,
            row["anchor_ny_date"],
            decision.stop_pct,
            eff["max_days"],
            eff["stop_pct"],
        )
        return {
            "accepted": True,
            "holding_updated": decision.holding_days is not None,
            "stop_updated": decision.stop_pct is not None,
            "id": res.get("id"),
            "refusals": list(decision.refusals),
        }

    def _exit_incident_failed(self, event: dict, ctx: dict, exc: BaseException) -> None:
        if ctx.get("incident_outcome_done"):
            return
        iid = self._exit_incident_of(event)
        if not iid:
            return
        inc = self.store.get_exit_incident(iid)
        if inc is None or inc["state"] in (exit_incident.RESOLVED, exit_incident.ORDER_WORKING, exit_incident.PARTIALLY_FILLED):
            return
        logger.warning("exit incident %s: processing of %s raised %s; back to TRIGGERED", iid, event.get("event_id"), type(exc).__name__)
        self._move_incident(iid, exit_incident.IncidentEvent(exit_incident.EV_ATTEMPT_FAILED, cause=exit_incident.CAUSE_RESEARCH_FAILED))

    def _orphaned_exit_incidents(self, res: dict | None) -> None:
        """POSITION_EXIT events orphaned in PROCESSING and failed by restart recovery: their incident -> TRIGGERED."""
        for eid in (res or {}).get("failed_exit_event_ids") or []:
            try:
                iid = self._exit_incident_of(self.store.get_event(eid))
                inc = self.store.get_exit_incident(iid) if iid else None
                if inc is not None and inc.get("last_event_id") == eid:
                    self._move_incident(iid, exit_incident.IncidentEvent(exit_incident.EV_ORPHAN_RECOVERED))
            except Exception:
                logger.exception("orphaned exit event %s: incident not moved", eid)

    def sync_exit_incidents(self, snap: dict | None = None, *, only: str | None = None) -> None:
        """Deliver order outcomes to open incidents (read from the store after submit / reconcile), only under the lease:
        a SELL that ended (FILLED, CANCELLED, REJECTED, BLOCKED, EXPIRED, RECONCILE_NOT_FOUND) -> ORDER_ENDED with the
        shares a fresh CONNECTED snapshot taken after the order ended still shows; a partly filled SELL -> PARTIAL_FILL;
        an UNDER_REVIEW incident whose event ended without an outcome (and nothing in flight) -> TRIGGERED (orphan). An
        order outcome is applied only while the incident still names that order (expected_last_order_ref, checked in the
        store's transaction). Then every open incident whose symbol a fresh CONNECTED snapshot shows flat, with that
        corroborated (exits.resolve_closed_incidents), is RESOLVED (POSITION_CLOSED)."""
        if not self._holds_lease():
            return
        icfg = self._incident_cfg()
        now = self.clock()
        snap = snap if snap is not None else self.store.latest_holdings_snapshot()
        taken = store_mod.snapshot_taken_if_fresh(snap, now, icfg.snapshot_max_age_seconds)
        qty_map = store_mod.snapshot_stk_quantities(snap) if taken is not None else None
        incs = self.store.list_exit_incidents(open_only=True, limit=100_000)
        for inc in incs:
            iid = inc["incident_id"]
            if only is not None and iid != only:
                continue
            sym = str(inc["symbol"]).upper()
            state = inc["state"]
            try:
                if state in (exit_incident.ORDER_WORKING, exit_incident.PARTIALLY_FILLED) and inc.get("last_order_ref"):
                    ref = str(inc["last_order_ref"])
                    o = self.store.get_order(ref)
                    if o is None or taken is None or qty_map is None:
                        continue
                    held = qty_map.get(sym, Decimal(0))
                    if not isinstance(held, Decimal):
                        continue
                    status = str(o.get("status") or "")
                    if order_state.is_terminal(status):
                        ended = exits._parse_or_none(o.get("terminal_confirmed_utc") or o.get("completed_utc"))
                        if ended is not None and taken <= ended:
                            continue  # the snapshot may not show the end of this order yet
                        st = "CANCELLED" if status == "RECONCILE_NOT_FOUND" else status
                        cause = None if st == "FILLED" else (self._non_counting_cause(snap) or exit_incident.CAUSE_ORDER_ENDED)
                        review = self._sell_review_from_order(inc, o) if cause == exit_incident.CAUSE_ORDER_ENDED and held > 0 else None
                        ended_ev = exit_incident.IncidentEvent(
                            exit_incident.EV_ORDER_ENDED, order_status=st, shares_held=held, cause=cause, sell_review=review
                        )
                        # applied only if the incident still names this order (a newer SELL may have replaced it since
                        # the read above); checked inside the store's transaction
                        self._move_incident(iid, ended_ev, expected_last_order_ref=ref)
                    elif status == "PARTIALLY_FILLED" and state == exit_incident.ORDER_WORKING and held > 0:
                        partial_ev = exit_incident.IncidentEvent(exit_incident.EV_PARTIAL_FILL, shares_held=held)
                        self._move_incident(iid, partial_ev, expected_last_order_ref=ref)
                elif state == exit_incident.UNDER_REVIEW and inc.get("last_event_id"):
                    ev = self.store.get_event(inc["last_event_id"])
                    if ev is not None and ev.get("status") in ("PENDING", "PROCESSING", "DEFERRED_TO_RTH"):
                        continue
                    if self.store.has_pending_exit_event(sym) or any(
                        o.get("action") == "SELL" for o in self.store.list_orders(statuses=store_mod.ACTIVE_ORDER_STATUSES, symbol=sym)
                    ):
                        continue
                    self._move_incident(iid, exit_incident.IncidentEvent(exit_incident.EV_ORPHAN_RECOVERED))
            except Exception:
                logger.exception("exit incident %s: outcome sync failed", iid)
        if only is None:
            exits.resolve_closed_incidents(self.store, snap, now, icfg)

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

    def _bf_caller_factory(self, model: str, retry_model: str | None = None):
        if self._default_caller is None:  # a caller was injected (tests, offline): use it for every model
            return self.llm_caller
        return llm.make_caller(self.cfg, model_override=model or None, retry_model=retry_model or None, failover_classes=llm.RESEARCH_FAILOVER)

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

    def send_backfill_closes_once(self) -> list[dict]:
        """Phase 1 P0 hardening: simulated downtime exits are counterfactual-only and NEVER create or submit orders.

        Still syncs statuses and recovers stuck orders for any pre-existing in-flight backfill close orders so they
        reconcile to terminal state and release share reservations cleanly.
        """
        rows = self.store.list_downtime_exits(("APPLIED",))
        self._sync_backfill_close_statuses(rows)
        return []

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

    def _bf_recover_stuck_close(self, order: dict, now_utc: dt.datetime) -> dict:
        """Move a pre-existing close order that can no longer get a status to PENDING_RECONCILE. It is never re-sent."""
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

    def _recover_stuck_orders_for_reconcile(self) -> None:
        """Periodic PENDING_SEND recovery (A4): a row is moved to PENDING_RECONCILE only once it can no longer be sent
        legitimately (authorization expired more than the grace ago, or no authorization row and older than the grace),
        under the executor's submit lock so it never interleaves with that row's submit. The LMT past cancel-after flip
        applies to backfill close orders only (_sync_backfill_close_statuses)."""
        with self._submit_lock():
            self.store.recover_uncertain_orders(self.clock(), grace_seconds=BACKFILL_CLOSE_STUCK_GRACE_S, only_unsendable=True)

    def reconcile_once(self) -> dict:
        if self.executor is None:
            return {"status": "NO_EXECUTOR"}
        self._recover_stuck_orders_for_reconcile()
        res = self.executor.reconcile_orders(self.store)
        snap = self.refresh_holdings_snapshot(probe_writable=False)
        try:  # Phase 3: order outcomes and fresh snapshots move the exit incidents (under the lease only)
            self.sync_exit_incidents(snap)
        except Exception:
            logger.exception("exit incident sync after reconcile failed")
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
        self._no_submit = bool(no_submit)
        self._stopping = False
        if once:
            self.acquire_lease()
        else:
            self.wait_for_lease(sleep_fn=sleep_fn)
        pool: concurrent.futures.ThreadPoolExecutor | None = None
        in_flight: dict[concurrent.futures.Future, dict] = {}
        # A3: every startup step runs under the finally that releases the lease. Order: acquire -> heartbeat ->
        # recover PENDING_SEND -> recover stale runs -> first reconcile; nothing is claimed or submitted before that
        # reconcile returns, and if it raises no event is processed.
        try:
            self.start_lease_heartbeat()
            gen = self.active_lease.lease_generation if self.active_lease is not None else None
            self.store.recover_uncertain_orders(self.clock(), grace_seconds=0)
            self._orphaned_exit_incidents(
                self.store.recover_stale_running_runs(self.clock(), stale_seconds=stale_secs, active_lease_generation=gen)
            )
            self.reconcile_once()
            last_rss: float | None = None
            last_sec: float | None = None
            last_finnhub: float | None = None
            last_massive: float | None = None
            last_macro: float | None = None
            last_prices: float | None = None
            last_kline: float | None = None
            last_watch: float | None = None
            last_mtf: float | None = None
            last_rec: float | None = time.monotonic()
            last_exits: float | None = None
            last_recover: float | None = time.monotonic()
            workers = self.effective_concurrency()
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers) if (not once and workers > 1) else None
            logger.info(
                "worker started: pid=%s lease_gen=%s prompt=%s llm=%s concurrency=%s watch_cap=%s watch_poll=%ss executor=%s%s%s",
                os.getpid(),
                gen,
                agent.PROMPT_VERSION,
                self.cfg.get("llm", {}).get("provider"),
                workers,
                watches.max_active_watches(self.cfg),
                watch_every,
                type(self.executor).__name__ if self.executor is not None else "none",
                " once" if once else "",
                " no-submit" if no_submit else "",
            )
            while True:
                mono = time.monotonic()
                self.raise_if_lease_lost()  # A2: heartbeat lost the lease -> fail closed, exit non-zero

                if pool is not None and in_flight:
                    for fut in [f for f in list(in_flight) if f.done()]:
                        ev = in_flight.pop(fut)
                        try:
                            fut.result()
                        except Exception as exc:
                            if isinstance(exc, lease.LeaseLost):
                                self._note_lease_lost(exc)  # G3: the next raise_if_lease_lost stops the loop
                            err_msg = f"{type(exc).__name__}: {exc}"
                            logger.exception("Background worker task failed for event %s", ev["event_id"])
                            self.store.mark_event_status(ev["event_id"], "FAILED", self.clock(), error=err_msg)

                if last_recover is None or (mono - last_recover) >= 300 or once:
                    self._orphaned_exit_incidents(
                        self.store.recover_stale_running_runs(
                            self.clock(),
                            stale_seconds=stale_secs,
                            active_lease_generation=gen,
                        )
                    )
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
                self.skip_old_news_once()
                self.gate_weak_triggers_once()
                self.scan_scheduled_review_once()
                if pool is not None:
                    while len(in_flight) < workers:
                        self.raise_if_lease_lost()
                        ev = self.store.claim_next_pending_event(
                            self.clock(),
                            worker_instance_id=self.worker_instance_id,
                            lease_generation=gen,
                        )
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
            self._stopping = True  # A1: no new work; queued research is cancelled below
            logger.info("worker stopped")
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            self._bf_shutdown_pool()
            try:
                self.release_lease()  # fence first, drain in-flight submits, stop heartbeat, then release the row
            except Exception:
                logger.exception("worker lease release failed")
            finally:
                self.stop_lease_heartbeat()  # on any BaseException too (idempotent)
