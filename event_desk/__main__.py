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
    legacy batch pipeline (daily bars -> alerts -> news -> agent -> MKT/OPG -> HTML report)
python -m event_desk step <decision_id> --reply-file=PATH [--no-submit]
    apply one model reply to a waiting manual decision
python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run] [--force]
    paper/testing only: simulate the exits missed during a desk outage from cached bars (no IBKR, no orders)
python -m event_desk holdings      print the IBKR paper snapshot (read-only connection)
python -m event_desk kill          create the kill-switch file: no order is sent until `python -m event_desk unkill`
python -m event_desk unkill
"""

from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal

from event_desk import agent, alpaca, api, backfill, book, data, ibkr, kline, llm, mtf, news, replay, report, settings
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
    """After a final decision: plan and send paper orders (if enabled), then rewrite the report."""
    ctx = agent.load_context(folder)
    orders = {"mode": ctx["execution"], "planned": [], "skipped": [], "results": [], "error": None}
    actionable = [d for d in rec.get("decisions", []) if d["action"] in ("BUY", "SELL")]
    if ctx["execution"] != "PAPER_SUBMIT":
        orders["error"] = ctx.get("execution_note") or "log only"
    elif no_submit:
        orders["error"] = "--no-submit: no order sent"
    elif rec["status"] != "OK":
        orders["error"] = "decision failed: no order sent"
    elif not actionable:
        orders["error"] = "no BUY or SELL decision: no order sent"
    else:
        try:
            snap = ibkr.snapshot(int(cfg["execution"]["port"]))
            ibkr.check_drawdown(snap, int(cfg["execution"]["max_drawdown_pct"]))
            last_close = {s["symbol"]: Decimal(str(s["features"]["close"])) for s in ctx["universe"]}
            planned, skipped = ibkr.plan_orders(actionable, snap, last_close, set(ctx["symbols"]), llm.MAX_TOTAL_BUY_PCT, ctx["max_position_pct"])
            orders.update(planned=planned, skipped=skipped)
            orders["results"] = ibkr.submit(planned, ctx["decision_id"], int(cfg["execution"]["port"]))
        except ibkr.BrokerError as exc:
            orders["error"] = str(exc)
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

    execution, exe_note = "LOG_ONLY", None
    if cfg["execution"]["mode"] != "paper_submit":
        exe_note = "execution mode is log_only in desk.toml"
    elif holdings["source"] != "ibkr_paper":
        exe_note = "holdings are not from the IBKR paper account, so no order is sent"
    elif ibkr.KILL_SWITCH.exists():
        exe_note = "kill switch is on (data/desk/STOP_ORDERS)"
    elif "--no-submit" in flags:
        exe_note = "--no-submit"
    else:
        execution = "PAPER_SUBMIT"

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
    executor = ibkr.PaperExecutor(port=port, expected_account=expected_acct, bars_timeout_seconds=ibkr.bars_timeout_seconds(cfg))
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
            stale_secs = max(300, int(cfg.get("worker", {}).get("research_timeout_seconds", 120)) * 2)
            rec_orph = store.recover_stale_running_runs(settings.utcnow(), stale_seconds=stale_secs)
            if rec_orph["recovered_runs"] or rec_orph["recovered_events"]:
                out(f"Recovered stale runs: {rec_orph['recovered_runs']} runs, {rec_orph['recovered_events']} events")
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
                exp_n = store.expire_stale_pending_news(settings.utcnow(), max_age_hours=max_pend_h)
                if exp_n:
                    out(f"Expired stale pending news: {exp_n}")
            proc = w.process_pending_events(no_submit=no_submit)
            rec = w.reconcile_once()
            out(f"Processed {len(proc)} events; reconcile: {rec}")
            return 0
        out("Starting event-driven desk worker (Ctrl+C to stop)...")
        try:
            w.run_forever(once=False, no_submit=no_submit)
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


def reconcile_cmd(out=print) -> int:
    cfg = settings.load()
    settings.ensure_dirs()
    with store_mod.DeskStore(settings.DB_PATH) as store:
        executor = ibkr.PaperExecutor(
            port=int(cfg["execution"]["port"]),
            expected_account=settings.configured_paper_account(cfg),
        )
        res = executor.reconcile_orders(store)
        snap = executor.fetch_snapshot(probe_writable=True)
        store.save_holdings_snapshot(snap)
        payload = {"reconcile": res, "connection_status": snap.get("connection_status"), "note": snap.get("connection_note")}
        out(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0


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
                    "latest_holdings_snapshot": snap,
                    "active_orders": len(open_orders),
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
