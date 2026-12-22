"""Command line (run from the repo root with the root .venv python):

python -m event_desk worker [--once] [--no-submit] [--no-news] [--workers=N]
    event-driven worker: fast news polling -> taxonomy -> parallel AI research -> risk -> paper orders -> reconcile
python -m event_desk api [--host=127.0.0.1] [--port=8003]
    local read/ingest HTTP API for the React frontend
python -m event_desk reconcile
    reconcile open / PENDING_RECONCILE paper orders with IBKR Paper Gateway
python -m event_desk status
    print kill switch, configured paper account, latest holdings snapshot, and pending orders
python -m event_desk quote <SYMBOL>
    fetch and print a live quote (IBKR primary -> Alpaca IEX fallback if configured)
python -m event_desk replay --from=YYYY-MM-DD --to=YYYY-MM-DD
    offline point-in-time historical replay (never submits external orders)
python -m event_desk run   [--no-llm] [--force-llm] [--no-news] [--offline] [--manual] [--no-submit]
    legacy batch pipeline (log-only; external order submission disabled)
python -m event_desk step <decision_id> --reply-file=PATH [--no-submit]
    apply one model reply to a waiting manual decision (log-only; external order submission disabled)
python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run] [--force]
    paper/testing only: simulate the exits missed during a desk outage from cached bars (no IBKR, no orders)
python -m event_desk backup [--dest=DIR]
    online consistent SQLite backup (safe while worker/API run; verifies integrity + SHA-256)
python -m event_desk restore <BACKUP_DB> [--force]
    restore SQLite backup while desk is stopped (preserves/creates STOP_ORDERS kill switch)
python -m event_desk.new_run [--practice-hkd=10000 --size-multiplier=5] [--yes]
    archive the database and start an empty one, optionally as a small practice account (preview without --yes)
python -m event_desk holdings      print the IBKR paper snapshot (read-only connection)
python -m event_desk kill          create the kill-switch file: no order is sent until `python -m event_desk unkill`
python -m event_desk unkill
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import socket
import sys
import threading
from decimal import Decimal
from pathlib import Path

from event_desk import agent, alpaca, api, backfill, backup, book, data, ibkr, kline, lease, llm, mtf, news, replay, report, settings
from event_desk import store as store_mod
from event_desk import worker as worker_mod
from event_desk.market_data import MarketDataService, bars_cooldown_minutes


def _decimals_to_str(x):
    if isinstance(x, Decimal):
        return str(x)
    if isinstance(x, dict):
        return {k: _decimals_to_str(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_decimals_to_str(v) for v in x]
    return x


def load_holdings(cfg: dict, offline: bool, last_close: dict, out=print) -> dict:
    """Holdings from the IBKR paper account (default) or from holdings.csv."""
    source = cfg.get("holdings", {}).get("source", "csv")
    if source == "ibkr_paper":
        if offline:
            return {"source": "unavailable", "note": "--offline: IBKR was not contacted", "rows": [], "total_priced_value": "0", "unpriced": []}
        try:
            snap = ibkr.snapshot(int(cfg["execution"]["port"]))
        except ibkr.BrokerError as exc:
            out(f"Holdings: {exc}")
            return {"source": "unavailable", "note": str(exc), "rows": [], "total_priced_value": "0", "unpriced": []}
        valued = book.value_holdings(ibkr.holdings_rows(snap), last_close)
        out(f"Holdings: IBKR paper account {snap['account']}: {len(snap['positions'])} positions, {len(snap['open_orders'])} open orders")
        return {
            "source": "ibkr_paper",
            "account": snap["account"],
            "taken_utc": snap["taken_utc"],
            "account_values": _decimals_to_str(snap["values"]),
            "open_orders": snap["open_orders"],
            **valued,
        }
    rows, created = book.load_holdings()
    note = "holdings.csv was just created as an empty template. Fill in your positions and cash, then run again." if created else None
    return {"source": "csv", "note": note, **book.value_holdings(rows, last_close)}


def finalize(folder, rec: dict, cfg: dict, no_submit: bool, out=print) -> dict:
    """After a final decision: legacy run/step stays log-only (never submits broker orders), then rewrites the report."""
    agent.load_context(folder)
    orders = {
        "mode": "LOG_ONLY",
        "planned": [],
        "skipped": [],
        "results": [],
        "error": "legacy run/step order submission is disabled (log_only); use event_desk worker",
    }
    (folder / "orders.json").write_text(json.dumps(orders, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in orders["results"]:
        out(f"  paper order {r['action']} {r['quantity']} {r['symbol']} MKT/OPG: {r['status']}")
    if orders["error"]:
        out(f"Orders: {orders['error']}")

    doc = json.loads((folder / "run_doc.json").read_text(encoding="utf-8"))
    doc.update(decision=rec, decision_note=None, orders=orders)
    (folder / "run_doc.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    html_path, _ = report.write(doc)
    with open(settings.RUN_LOG, "a", encoding="utf-8", newline="\n") as f:
        row = {
            "event": "decision",
            "at_utc": settings.utcnow().isoformat(timespec="seconds"),
            "decision_id": rec["decision_id"],
            "status": rec["status"],
            "tool_calls": len(rec.get("tool_calls", [])),
            "decisions": len(rec.get("decisions", [])),
            "orders": [[r["symbol"], r["action"], r["quantity"], r["status"]] for r in orders["results"]],
            "orders_note": orders["error"],
        }
        f.write(json.dumps(row) + "\n")
    out(f"Decision {rec['decision_id']}: {rec['status']}, {len(rec.get('decisions', []))} decisions, {len(rec.get('tool_calls', []))} tool calls")
    out(f"Report: {html_path}")
    return orders


def run(argv: list[str], out=print) -> int:
    flags = set(argv)
    offline = "--offline" in flags
    cfg = settings.load()
    settings.ensure_dirs()
    now = settings.utcnow()
    etfs = cfg["etfs"]
    symbols = [e.symbol for e in etfs]
    client = None
    if not offline:
        key = settings.massive_key()
        if key:
            client = data.Massive(key, spacing=int(cfg["prices"]["spacing_seconds"]))
        else:
            out("No Massive key in the environment: using cached prices only.")

    out("Prices:")
    price_status = data.update(client, symbols, now, int(cfg["prices"]["history_calendar_days"]), out) if client else {}
    analysis, issues, last_close = {}, [], {}
    for e in etfs:
        bars = data.load(e.symbol)
        if not bars:
            issues.append(f"{e.symbol}: no cached bars")
            continue
        issues += [f"{e.symbol} {x}" for x in data.check_bars(bars)[:5]]
        last_close[e.symbol] = bars[-1].c
        a = kline.analyze(bars)
        if a is None:
            issues.append(f"{e.symbol}: fewer than {kline.MIN_BARS} bars")
            continue
        analysis[e.symbol] = a
    if not analysis:
        out("No price data available; nothing to do.")
        return 1
    as_of = max(a["asof"] for a in analysis.values())
    stale = sorted(s for s, a in analysis.items() if a["asof"] != as_of)
    if stale:
        issues.append("bars older than the newest bar date: " + ", ".join(stale))

    out("News:")
    if offline or "--no-news" in flags:
        news_status = {"new": 0, "sources": {"(skipped)": "not fetched"}}
    else:
        news_status = news.collect(cfg, client, now, out)
    recent = news.recent(now, int(cfg["trigger"]["news_lookback_hours"]), int(cfg["llm"]["max_news_items"]))

    holdings = load_holdings(cfg, offline, last_close, out)
    held = sorted({r["symbol"] for r in holdings["rows"] if r["symbol"] != "CASH" and Decimal(r["quantity"]) != 0})
    trig = book.trigger(analysis, set(held), news_status["new"], cfg)

    by_symbol = {e.symbol: e for e in etfs}
    sym_docs = [
        {"symbol": s, "leverage": by_symbol[s].leverage, "side": by_symbol[s].side, "theme": by_symbol[s].theme, **a} for s, a in analysis.items()
    ]
    sym_docs = _decimals_to_str(sym_docs)

    execution = "LOG_ONLY"
    exe_note = "legacy run/step order submission is disabled (log_only); use event_desk worker"

    decision_id = f"{as_of}_{now.strftime('%H%M%S')}"
    doc = {
        "as_of": as_of,
        "decision_id": decision_id,
        "generated_utc": now.isoformat(timespec="seconds"),
        "generated_taipei": settings.taipei(now),
        "mode": execution,
        "mode_note": exe_note,
        "holdings": holdings,
        "symbols": sym_docs,
        "data_issues": issues,
        "trigger": trig,
        "decision": None,
        "decision_note": None,
        "orders": None,
        "news": recent,
        "news_sources": news_status["sources"],
    }
    call_model = not (offline or "--no-llm" in flags) and (trig["fire"] or "--force-llm" in flags)
    if not call_model:
        doc["decision_note"] = (
            "The model was not called (--no-llm or --offline)."
            if (offline or "--no-llm" in flags)
            else "The trigger did not fire, so the model was not called."
        )
    folder = None
    if call_model:
        model_holdings = {k: v for k, v in holdings.items() if k != "account"}
        ctx = {
            "decision_id": decision_id,
            "as_of": as_of,
            "created_utc": now.isoformat(timespec="seconds"),
            "provider": cfg["llm"]["provider"],
            "max_steps": int(cfg["llm"]["max_steps"]),
            "max_position_pct": int(cfg["llm"]["max_position_pct"]),
            "execution": execution,
            "execution_note": exe_note,
            "symbols": symbols,
            "held": held,
            "trigger_reasons": trig["reasons"],
            "holdings": model_holdings,
            "universe": sym_docs,
        }
        folder = agent.save_context(ctx)
        doc["decision_note"] = f"Waiting for the agent (decision {decision_id})."
        (folder / "run_doc.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    html_path, _ = report.write(json.loads(json.dumps(doc, default=str)))
    with open(settings.RUN_LOG, "a", encoding="utf-8", newline="\n") as f:
        row = {
            "event": "run",
            "run_utc": now.isoformat(timespec="seconds"),
            "as_of": as_of,
            "mode": execution,
            "holdings_source": holdings["source"],
            "symbols_analysed": len(analysis),
            "alerts": trig["n_alerts"],
            "news_new": news_status["new"],
            "trigger_fired": trig["fire"],
            "decision_id": decision_id if call_model else None,
            "massive_calls": [list(c) for c in client.calls] if client else [],
            "price_status": price_status,
            "data_issues": len(issues),
        }
        f.write(json.dumps(row) + "\n")
    out(f"Bars to {as_of}: {len(analysis)} symbols, {trig['n_alerts']} alerts, {len(recent)} recent news items.")
    out(f"Trigger: {'FIRED' if trig['fire'] else 'not fired'} ({'; '.join(trig['reasons']) or 'no reason met'})")
    out(f"Execution: {execution}{' (' + exe_note + ')' if exe_note else ''}")
    if not call_model:
        out(f"Report: {html_path}")
        return 0
    if "--manual" in flags:
        p = agent.write_next_prompt(folder)
        out(f"Manual agent: system prompt and first prompt are in {folder}")
        out(f"  reply with one JSON object, then: python -m event_desk step {decision_id} --reply-file=<file>   (next prompt: {p.name})")
        return 0
    out("Agent: calling the model step by step...")
    rec = agent.run_loop(folder, llm.make_caller(cfg), out)
    finalize(folder, rec, cfg, "--no-submit" in flags, out)
    return 0 if rec["status"] == "OK" else 1


def step_cmd(argv: list[str], out=print) -> int:
    if not argv or argv[0].startswith("--"):
        out("usage: python -m event_desk step <decision_id> --reply-file=PATH [--no-submit]")
        return 2
    folder = agent.folder_for(argv[0])
    reply_file = next((a.split("=", 1)[1] for a in argv if a.startswith("--reply-file=")), None)
    if not (folder / "context.json").exists() or not reply_file:
        out("unknown decision id, or --reply-file missing")
        return 2
    if (folder / "orders.json").exists():
        out("this decision is already final")
        return 2
    outcome = agent.step(folder, open(reply_file, encoding="utf-8").read())
    last = agent.load_transcript(folder)[-1]
    if not outcome["done"]:
        p = agent.write_next_prompt(folder)
        out(f"{last['role']} {last.get('name', '')} done; next prompt: {p}")
        return 0
    rec = agent.record(folder, outcome, ["manual_file"])
    finalize(folder, rec, settings.load(), "--no-submit" in argv, out)
    return 0 if rec["status"] == "OK" else 1


def _build_worker_deps(cfg: dict, store: store_mod.DeskStore, offline_news: bool = False):
    port = int(cfg.get("execution", {}).get("port", ibkr.PAPER_PORT))
    expected_acct = settings.configured_paper_account(cfg)
    executor = ibkr.PaperExecutor(
        port=port,
        expected_account=expected_acct,
        cfg=cfg,
        baseline_path=ibkr.BASELINE,
        max_drawdown_pct=int(cfg.get("execution", {}).get("max_drawdown_pct", 30)),
        bars_timeout_seconds=ibkr.bars_timeout_seconds(cfg),
    )
    allow_yf = bool(cfg.get("mtf", {}).get("allow_yfinance_fallback", True))
    fb_q, fb_1m, fb_tf = alpaca.make_fallbacks(cfg, yf_fallback=mtf.fetch_yf_bars if allow_yf else None)
    market_data = MarketDataService(
        store=store,
        quote_fetcher=executor.fetch_quote,
        intraday_fetcher=executor.fetch_intraday_bars,
        timeframe_fetcher=executor.fetch_timeframe_bars,
        fallback_timeframe_fetcher=fb_tf,
        fallback_quote_fetcher=fb_q,
        fallback_intraday_fetcher=fb_1m,
        fallback_cooldown_minutes=bars_cooldown_minutes(cfg),
    )
    market_data.nav_fetcher = executor.fetch_etf_nav  # read-only NAV ticks for the get_etf_nav research tool
    client = None
    if not offline_news:
        key = settings.massive_key()
        if key:
            client = data.Massive(key, spacing=int(cfg["prices"]["spacing_seconds"]))
    return executor, market_data, client


def worker_cmd(argv: list[str], out=print) -> int:
    flags = set(argv)
    once = "--once" in flags
    no_submit = "--no-submit" in flags
    no_news = "--no-news" in flags
    workers_raw = next((a.split("=", 1)[1] for a in argv if a.startswith("--workers=")), None)
    workers_override = max(1, int(workers_raw)) if (workers_raw and workers_raw.isdigit()) else None
    cfg = settings.load()
    settings.ensure_dirs()
    worker_mod.configure_logging()
    info = llm.active_provider_info(cfg)
    out(f"LLM provider: {info['effective_provider']} ({info['model']})")
    if not info["key_or_cli_present"]:
        env_path = settings.ensure_env_template()
        if info["effective_provider"] == "claude_cli":
            out(
                "Error: `claude` CLI is not found on PATH. Install/login to Claude CLI, "
                f'or set provider = "api" in event_desk/config/desk.toml and configure ANTHROPIC_API_KEY / POE_API_KEY in {env_path}.'
            )
        else:
            out(
                f"Error: no LLM API key configured (claude_cli fallback is disabled). "
                f"Set ANTHROPIC_API_KEY or POE_API_KEY in PowerShell or in {env_path}."
            )
        return 2
    with store_mod.DeskStore(settings.DB_PATH) as store:
        if store.sqlite_runtime.wal_fix != "FIXED":
            out(f"WARNING: {store.sqlite_runtime.message}")
        store.migrate_legacy_files(cfg)
        executor, market_data, client = _build_worker_deps(cfg, store, offline_news=no_news)
        w = worker_mod.DeskWorker(
            cfg=cfg,
            store=store,
            market_data=market_data,
            executor=executor,
            massive_client=client,
            research_concurrency=workers_override,
        )
        out(f"Research workers: {w.effective_concurrency()}")
        if once:
            try:
                w.acquire_lease()
            except lease.LeaseHeld as exc:
                out(f"Error: {exc}")
                return 2
            try:
                w.start_lease_heartbeat()  # A2: renewed from its own thread for the whole --once pass
                stale_secs = agent.stale_cutoff_seconds(cfg)
                rec_ord = store.recover_uncertain_orders(w.clock(), grace_seconds=0)
                if rec_ord["recovered_orders"]:
                    out(f"Moved uncertain PENDING_SEND orders to PENDING_RECONCILE: {rec_ord['recovered_orders']}")
                gen = w.active_lease.lease_generation if w.active_lease else None
                rec_orph = store.recover_stale_running_runs(w.clock(), stale_seconds=stale_secs, active_lease_generation=gen)
                if rec_orph["recovered_runs"] or rec_orph["recovered_events"]:
                    out(f"Recovered stale runs: {rec_orph['recovered_runs']} runs, {rec_orph['recovered_events']} events")
                rec_first = w.reconcile_once()
                out(f"Startup reconcile: {rec_first}")
                pr_res = w.refresh_daily_prices_once()
                out(f"Prices refresh (to {pr_res['target']}): {len(pr_res['updated'])} updated")
                if not no_news:
                    poll_res = w.poll_news_once(include_massive=client is not None)
                    sec_res = w.poll_sec_edgar_once()
                    fh_res = w.poll_finnhub_once()
                    out(
                        f"News poll: {poll_res['new_items']} RSS/Massive, "
                        f"{sec_res['new_items']} SEC-8K, {fh_res['new_items']} Finnhub"
                    )
                kl_res = w.scan_kline_alerts_once()
                out(f"K-line scan: {kl_res['scanned']} symbols, {len(kl_res['events_created'])} alerts")
                mtf_res = w.scan_mtf_setups_once()
                out(f"MTF scan: {mtf_res['scanned']} symbols, {len(mtf_res['events_created'])} setups")
                max_pend_h = float(cfg.get("news", {}).get("max_pending_news_age_hours", 4))
                if max_pend_h > 0:
                    exp_n = store.expire_stale_pending_news(w.clock(), max_age_hours=max_pend_h)
                    if exp_n:
                        out(f"Expired stale pending news: {exp_n}")
                w.skip_old_news_once()
                w.raise_if_lease_lost()
                proc = w.process_pending_events(no_submit=no_submit)
                w.raise_if_lease_lost()
                rec = w.reconcile_once()
                out(f"Processed {len(proc)} events; reconcile: {rec}")
                return 0
            except lease.LeaseLost as exc:
                out(f"Error: {exc}")
                return 2
            finally:
                w.release_lease()
        out("Starting event-driven desk worker (Ctrl+C to stop)...")
        try:
            w.run_forever(once=False, no_submit=no_submit)
        except (lease.LeaseHeld, lease.LeaseLost) as exc:
            out(f"Error: {exc}")
            return 2
        except KeyboardInterrupt:
            out("Worker stopped.")
        return 0


def api_cmd(argv: list[str], out=print) -> int:
    cfg = settings.load()
    settings.ensure_dirs()
    worker_mod.configure_logging()
    wcfg = cfg.get("worker", {})
    host = next((a.split("=", 1)[1] for a in argv if a.startswith("--host=")), str(wcfg.get("api_host", "127.0.0.1")))
    port = int(next((a.split("=", 1)[1] for a in argv if a.startswith("--port=")), int(wcfg.get("api_port", 8003))))
    if host not in ("127.0.0.1", "localhost"):
        out(f"Refused non-local host {host!r}: desk API binds to localhost only.")
        return 2
    out(f"Starting desk API on http://{host}:{port} ...")
    api.serve(host=host, port=port)
    return 0


CLI_LEASE_MIN_TTL_SECONDS = 120.0
RESTORE_LEASE_TTL_SECONDS = 600.0
CLI_LEASE_RENEW_SECONDS_DEFAULT = 15.0
_cli_logger = logging.getLogger("event_desk.cli")


class _CliLeaseHeartbeat:
    """Keeps a CLI command's worker lease alive while the command runs: a daemon thread renews it every renew_seconds
    with store.renew_worker_lease (lease.renew, the same renewal the worker's heartbeat thread uses). A LeaseLost there
    is kept and never re-acquired; check() then raises it, so the command stops before its next write. stop() is
    idempotent and joins the thread (call it in a finally block)."""

    def __init__(self, store, held: lease.Lease, *, ttl_seconds: float, renew_seconds: float, clock=settings.utcnow) -> None:
        self._store = store
        self.current = held
        self.ttl_seconds = float(ttl_seconds)
        self.renew_seconds = max(0.01, float(renew_seconds))
        self._clock = clock
        self._stop = threading.Event()
        self._lost: BaseException | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="desk-cli-lease-heartbeat", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self.renew_seconds):
            try:
                self.current = self._store.renew_worker_lease(self.current, ttl_seconds=self.ttl_seconds, now_utc=self._clock())
            except lease.LeaseLost as exc:
                self._lost = exc
                _cli_logger.error("CLI worker lease LOST (%s); the command stops before its next write", exc)
                return
            except Exception:  # sqlite busy etc.: retry at the next beat; the lease simply expires if it never succeeds
                _cli_logger.exception("CLI worker lease renewal failed; retrying at the next beat")

    @property
    def lost(self) -> bool:
        return self._lost is not None

    def check(self, now_utc: dt.datetime | None = None) -> None:
        """Raise lease.LeaseLost when the heartbeat lost the lease or the lease is no longer held."""
        if self._lost is not None:
            raise lease.LeaseLost(f"CLI lease lost: {self._lost}") from self._lost
        self._store.assert_worker_lease(self.current, now_utc=now_utc or self._clock())

    def stop(self, timeout: float = 15.0) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(timeout)


def _cli_renew_seconds(cfg: dict, ttl_seconds: float) -> float:
    try:
        renew = float((cfg.get("worker") or {}).get("lease_renew_seconds", CLI_LEASE_RENEW_SECONDS_DEFAULT))
    except (TypeError, ValueError, AttributeError):
        renew = CLI_LEASE_RENEW_SECONDS_DEFAULT
    return max(1.0, min(renew, ttl_seconds / 3.0))


def _cli_lease(store, kind: str, ttl_seconds: float) -> lease.Lease:
    """Take the worker lease itself (same lease name, distinct holder id) for the duration of a CLI command. Atomic:
    raises lease.LeaseHeld while a live worker holds it, and no worker can start until the command releases it."""
    return store.acquire_worker_lease(
        worker_instance_id=f"cli-{kind}-{lease.new_instance_id()[:12]}",
        ttl_seconds=ttl_seconds,
        now_utc=settings.utcnow(),
        pid=os.getpid(),
        host=socket.gethostname(),
    )


def reconcile_cmd(out=print) -> int:
    cfg = settings.load()
    settings.ensure_dirs()
    ttl = max(float(cfg.get("worker", {}).get("lease_ttl_seconds", 90)), CLI_LEASE_MIN_TTL_SECONDS)
    with store_mod.DeskStore(settings.DB_PATH) as store:
        # A7 / I7: a running worker owns reconciliation (and may cancel orders). The command holds the worker lease
        # for its whole run (no check-then-act gap): refused while a worker holds it; a worker cannot start meanwhile.
        try:
            held = _cli_lease(store, "reconcile", ttl)
        except lease.LeaseHeld as exc:
            out(
                f"Refused reconcile: worker lease held by {exc.holder_instance_id} "
                f"(pid={exc.pid}) until {exc.expires_utc}. The running worker reconciles; stop it first."
            )
            return 2
        # F7: the lease is renewed by a heartbeat for the whole command; a lost lease stops it before the next write
        hb = _CliLeaseHeartbeat(store, held, ttl_seconds=ttl, renew_seconds=_cli_renew_seconds(cfg, ttl))
        hb.start()
        try:
            executor = ibkr.PaperExecutor(
                port=int(cfg["execution"]["port"]),
                expected_account=settings.configured_paper_account(cfg),
            )

            def _lease_check(now_utc: dt.datetime) -> None:
                hb.check(now_utc)

            executor.lease_checker = _lease_check  # a cancel is a broker write: it needs this command's live lease
            executor.lease_generation_getter = lambda: held.lease_generation
            hb.check()
            res = executor.reconcile_orders(store)
            hb.check()
            snap = executor.fetch_snapshot(probe_writable=True)
            hb.check()
            store.save_holdings_snapshot(snap)
            payload = {"reconcile": res, "connection_status": snap.get("connection_status"), "note": snap.get("connection_note")}
            out(json.dumps(payload, ensure_ascii=False, indent=1, default=str))
            return 0
        except lease.LeaseLost as exc:
            out(f"Reconcile stopped: worker lease lost ({exc}); nothing further was written.")
            return 3
        finally:
            hb.stop()
            try:
                store.release_worker_lease(hb.current, now_utc=settings.utcnow())
            except Exception as rel_exc:  # the lease then simply expires
                out(f"WARNING: could not release the reconcile lease ({type(rel_exc).__name__}); it expires on its own")


def status_cmd(out=print) -> int:
    cfg = settings.load()
    settings.ensure_dirs()
    with store_mod.DeskStore(settings.DB_PATH) as store:
        snap = store.latest_holdings_snapshot()
        open_orders = store.list_open_or_reconcile_orders()
        acct = settings.configured_paper_account(cfg)
        out(
            json.dumps(
                {
                    "kill_switch": ibkr.KILL_SWITCH.exists(),
                    "configured_paper_account": ibkr.mask(acct) if acct else "",
                    "execution_mode": cfg["execution"]["mode"],
                    "llm_provider": llm.active_provider_info(cfg),
                    "data_source_keys": {
                        "massive": bool(settings.massive_key()),
                        "finnhub": bool(settings.finnhub_key()),
                        "fred": bool(settings.fred_key()),
                        "alpaca": settings.alpaca_configured(),
                    },
                    "quote_fallback": str(cfg.get("intraday", {}).get("quote_fallback") or ""),
                    "research_concurrency": int(cfg.get("worker", {}).get("research_concurrency", 3)),
                    "env_file": str(settings.ENV_FILE),
                    "env_file_exists": settings.ENV_FILE.exists(),
                    "sqlite_runtime": {
                        "version": store.sqlite_runtime.version,
                        "wal_fix": store.sqlite_runtime.wal_fix,
                        "journal_mode": store.sqlite_runtime.journal_mode,
                        "synchronous": store.sqlite_runtime.synchronous,
                        "message": store.sqlite_runtime.message,
                    },
                    "worker_lease": store.current_worker_lease(),
                    "latest_holdings_snapshot": snap,
                    "active_orders": len(open_orders),
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return 0


def backup_cmd(argv: list[str], out=print) -> int:
    dest_raw = next((a.split("=", 1)[1] for a in argv if a.startswith("--dest=")), None)
    dest_dir = Path(dest_raw) if dest_raw else (settings.DATA / "backups")
    settings.ensure_dirs()
    try:
        res = backup.online_backup(settings.DB_PATH, dest_dir, now_utc=settings.utcnow())
    except backup.BackupError as exc:
        out(f"Backup failed: {exc}")
        return 1
    out(
        json.dumps(
            {
                "backup_db": str(res.path),
                "sha256": res.sha256,
                "page_count": res.page_count,
                "user_version": res.user_version,
                "integrity_ok": res.integrity_ok,
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


def _restored_lock_reasons(prior: dict | None) -> list[str]:
    reasons = ["RESTORED_FROM_BACKUP"]
    for r in (prior or {}).get("reasons") or []:
        if str(r) not in reasons:
            reasons.append(str(r))
    return reasons


def restore_cmd(argv: list[str], out=print) -> int:
    positional = [a for a in argv if not a.startswith("--")]
    if not positional:
        out("usage: python -m event_desk restore <BACKUP_DB> [--force]")
        return 2
    backup_db = Path(positional[0])
    force = "--force" in set(argv)
    now = settings.utcnow()
    held: lease.Lease | None = None
    prior_lock: dict | None = None
    if settings.DB_PATH.exists():
        # I7: hold the worker lease (distinct holder) while the file is replaced, so no worker can start in between
        with store_mod.DeskStore(settings.DB_PATH) as store:
            try:
                held = _cli_lease(store, "restore", RESTORE_LEASE_TTL_SECONDS)
            except lease.LeaseHeld as exc:
                out(
                    f"Refused restore: worker lease held by {exc.holder_instance_id} "
                    f"(pid={exc.pid}) until {exc.expires_utc}. Stop worker first."
                )
                return 2
            except Exception:
                out("Refused restore: existing worker lease is unreadable; stop worker first.")
                return 2
            # F7: renewed while this database is open; the heartbeat is stopped (joined) before the connection closes,
            # because the file cannot be replaced while any connection is open (and the restored file has its own row)
            renew = _cli_renew_seconds({}, RESTORE_LEASE_TTL_SECONDS)
            hb = _CliLeaseHeartbeat(store, held, ttl_seconds=RESTORE_LEASE_TTL_SECONDS, renew_seconds=renew)
            hb.start()
            try:
                try:
                    prior_lock = store.get_reconciliation_lock()
                except Exception:
                    prior_lock = {"reasons": ["UNREADABLE_LOCK_VALUE"]}
                hb.check()
            except lease.LeaseLost as exc:
                out(f"Refused restore: worker lease lost ({exc}); nothing was replaced.")
                return 3
            finally:
                hb.stop()
                held = hb.current
        # the connection is closed before the file is replaced (Windows cannot replace an open database)
    try:
        res = backup.restore_backup(
            backup_db,
            settings.DB_PATH,
            kill_switch_path=ibkr.KILL_SWITCH,
            now_utc=now,
            force=force,
        )
    except backup.BackupError as exc:
        out(f"Restore failed: {exc}")
        if held is not None:
            try:
                with store_mod.DeskStore(settings.DB_PATH) as store:
                    store.release_worker_lease(held, now_utc=settings.utcnow())
            except Exception as rel_exc:  # the lease then simply expires
                out(f"WARNING: could not release the restore lease ({type(rel_exc).__name__}); it expires on its own")
        return 1
    # Restore never clears RECONCILIATION_REQUIRED: the restored database starts with it set (the backup can be older
    # than the broker's state), carrying any reasons the replaced database had. Only a clean reconcile run clears it.
    try:
        with store_mod.DeskStore(settings.DB_PATH) as store:
            lock = store.set_reconciliation_lock(
                reasons=_restored_lock_reasons(prior_lock), run_id=None, now_utc=settings.utcnow(), details={"restored_from": str(backup_db)}
            )
    except Exception as exc:
        out(f"Restore done but RECONCILIATION_REQUIRED could not be set ({type(exc).__name__}: {exc}); kill switch stays on")
        return 1
    out(
        json.dumps(
            {
                "dest_db": str(res.dest_db),
                "moved_aside": [str(p) for p in res.moved_aside],
                "kill_switch_was_present": res.kill_switch_was_present,
                "kill_switch_active_after": res.kill_switch_active_after,
                "reconciliation_required": True,
                "reconciliation_reasons": lock.get("reasons"),
            },
            ensure_ascii=False,
            indent=1,
        )
    )
    return 0


def quote_cmd(argv: list[str], out=print) -> int:
    if not argv or argv[0].startswith("--"):
        out("usage: python -m event_desk quote <SYMBOL>")
        return 2
    sym = argv[0].upper()
    cfg = settings.load()
    if sym not in {e.symbol for e in cfg.get("etfs") or []}:
        out(f"unknown symbol {sym!r}")
        return 2
    with store_mod.DeskStore(settings.DB_PATH) as store:
        _, market_data, _ = _build_worker_deps(cfg, store, offline_news=True)
        q = market_data.get_quote(sym, settings.utcnow(), is_replay=False)
        out(json.dumps(q.to_dict(), ensure_ascii=False, indent=1))
        return 0 if q.available else 1


def replay_cmd(argv: list[str], out=print) -> int:
    from_s = next((a.split("=", 1)[1] for a in argv if a.startswith("--from=")), None)
    to_s = next((a.split("=", 1)[1] for a in argv if a.startswith("--to=")), None)
    if not from_s or not to_s:
        out("usage: python -m event_desk replay --from=YYYY-MM-DD --to=YYYY-MM-DD")
        return 2
    cfg = settings.load()
    settings.ensure_dirs()
    with store_mod.DeskStore(settings.DB_PATH) as store:
        items = news.load_store()
        res = replay.run_replay(
            store=store,
            cfg=cfg,
            start_date=dt.date.fromisoformat(from_s),
            end_date=dt.date.fromisoformat(to_s),
            news_fixtures=items,
            llm_caller=llm.make_caller(cfg),
        )
        out(json.dumps(res, ensure_ascii=False, indent=1))
        return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    cmd = argv[0] if argv else ""
    settings.ensure_dirs()
    settings.load_local_env()
    if cmd == "worker":
        return worker_cmd(argv[1:])
    if cmd == "api":
        return api_cmd(argv[1:])
    if cmd == "reconcile":
        return reconcile_cmd()
    if cmd == "status":
        return status_cmd()
    if cmd == "quote":
        return quote_cmd(argv[1:])
    if cmd == "replay":
        return replay_cmd(argv[1:])
    if cmd == "run":
        return run(argv[1:])
    if cmd == "step":
        return step_cmd(argv[1:])
    if cmd == "backfill":
        return backfill.backfill_cmd(argv[1:])
    if cmd == "backup":
        return backup_cmd(argv[1:])
    if cmd == "restore":
        return restore_cmd(argv[1:])
    if cmd == "holdings":
        try:
            snap = ibkr.snapshot(int(settings.load()["execution"]["port"]))
        except ibkr.BrokerError as exc:
            print(exc)
            return 1
        print(json.dumps(_decimals_to_str(snap), indent=1))
        return 0
    if cmd == "kill":
        ibkr.KILL_SWITCH.write_text("orders off\n", encoding="utf-8")
        print(f"Kill switch on: {ibkr.KILL_SWITCH}")
        return 0
    if cmd == "unkill":
        ibkr.KILL_SWITCH.unlink(missing_ok=True)
        print("Kill switch off.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
