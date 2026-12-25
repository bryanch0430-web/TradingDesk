"""Read-only views behind GET /api/desk/status and GET /api/desk/triggers.

build_status: is the desk really working (database, worker, broker, reconciliation, prices, AI)?
build_triggers: what may wake the AI next, what is waiting for the next hourly review, what fired and how it ended.

Both report codes and numbers only; the page owns the wording. Neither writes, calls the broker or fetches a price: the
broker state is the worker's own last record, because the API's connection says nothing about the worker's. A part that
fails is reported as unknown (status) or named in `errors` (triggers); it never hides the other parts.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import logging
import sqlite3
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation

from event_desk import agent, calendar, data, lease, mtf, release_guard, settings, trigger_gate
from event_desk import store as store_mod

logger = logging.getLogger(__name__)

OK, IDLE, WARN, BAD, UNKNOWN = "ok", "idle", "warn", "bad", "unknown"
_SEVERITY = {OK: 0, IDLE: 0, UNKNOWN: 1, WARN: 1, BAD: 2}

# The worker loop reconciles and stores a holdings snapshot every 15 s, but one research run can hold it for minutes (longest
# healthy gap seen on the paper desk: 198 s).
LOOP_STALL_S = 300
SNAPSHOT_OLD_S = 300
RECONCILE_OLD_S = 300
PRICES_OLD_S = 900  # the setup scanner refreshes every fund's 5m bars each 300 s in RTH
DAILY_BARS_GRACE_MIN = 480  # the free daily-price plan publishes a session hours after its close

RUN_PROBLEMS = ("FAILED", "TIMEOUT", "INTERRUPTED", "STALE_DATA", "INSUFFICIENT_DATA")
DEAD_ORDER_STATUSES = ("REJECTED", "BLOCKED", "RECONCILE_NOT_FOUND")
WATCH_BARS = 80  # the same window worker.scan_kline_watches_once evaluates, so VWAP and SMA20 agree
TEXT_CHARS = 300
_D100 = Decimal(100)
_Q2 = Decimal("0.01")


def _age(now_utc: dt.datetime, stamp: object) -> int | None:
    """Whole seconds since an ISO time; None when unreadable, 0 when slightly in the future."""
    try:
        return max(0, int((now_utc - settings.parse_utc(stamp)).total_seconds()))
    except Exception:
        return None


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def _clip(text: object) -> str:
    return str(text or "").strip()[:TEXT_CHARS]


def _json(raw: object, default):
    try:
        val = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return default
    return val if isinstance(val, type(default)) else default


def _market(now_utc: dt.datetime) -> dict:
    s = calendar.session_info(now_utc)
    return {k: s.get(k) for k in ("session", "ny_date", "is_trading_day", "is_early_close", "rth_open_utc", "rth_close_utc", "next_rth_open_utc")}


# ------------------------------------------------------------------ status


def _worker_check(conn: sqlite3.Connection, now_utc: dt.datetime) -> dict:
    row = lease.current(conn)
    if row is None:
        return {"state": BAD, "code": "NEVER_STARTED"}
    out = {"heartbeat_utc": row["renewed_utc"], "age_seconds": _age(now_utc, row["renewed_utc"]), "lease_expires_utc": row["lease_expires_utc"]}
    if row["released_utc"]:
        return {**out, "state": BAD, "code": "STOPPED", "stopped_utc": row["released_utc"]}
    if settings.parse_utc(row["lease_expires_utc"]) <= now_utc:
        return {**out, "state": BAD, "code": "NO_HEARTBEAT"}
    # The heartbeat has its own thread: it keeps beating while the main loop hangs, so look at the loop's own work too.
    loop = conn.execute("SELECT MAX(started_utc) FROM reconcile_runs").fetchone()[0]
    ages = [a for a in (_age(now_utc, loop), _age(now_utc, row["acquired_utc"])) if a is not None]
    out["loop_age_seconds"] = min(ages) if ages else None
    stalled = not ages or min(ages) > LOOP_STALL_S
    return {**out, "state": WARN if stalled else OK, "code": "LOOP_STALLED" if stalled else "RUNNING"}


def _broker_check(conn: sqlite3.Connection, now_utc: dt.datetime) -> dict:
    row = conn.execute("SELECT taken_utc, connection_status FROM holdings_snapshots ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return {"state": UNKNOWN, "code": "NO_SNAPSHOT"}
    out = {"snapshot_utc": row["taken_utc"], "age_seconds": _age(now_utc, row["taken_utc"]), "last_status": row["connection_status"]}
    if out["age_seconds"] is None or out["age_seconds"] > SNAPSHOT_OLD_S:
        return {**out, "state": UNKNOWN, "code": "SNAPSHOT_OLD"}
    ok = row["connection_status"] == "CONNECTED"
    return {**out, "state": OK if ok else BAD, "code": "CONNECTED" if ok else "DISCONNECTED"}


def _reconcile_check(store: store_mod.DeskStore, conn: sqlite3.Connection, now_utc: dt.datetime) -> dict:
    lock = store.get_reconciliation_lock()
    row = conn.execute(
        "SELECT started_utc, completed_utc, result, open_orders_ok, executions_ok, positions_ok FROM reconcile_runs "
        "ORDER BY started_utc DESC, rowid DESC LIMIT 1"
    ).fetchone()
    out: dict = {"locked": lock is not None, "lock_reasons": [_clip(r) for r in (lock or {}).get("reasons") or []]}
    if row is not None:
        stamp = row["completed_utc"] or row["started_utc"]
        out |= {
            "last_run_utc": stamp,
            "age_seconds": _age(now_utc, stamp),
            "result": row["result"],
            "incomplete_streak": store.incomplete_reconcile_streak(),
        }
    if lock is not None:
        return {**out, "state": BAD, "code": "LOCKED"}
    if row is None:
        return {**out, "state": UNKNOWN, "code": "NEVER_RUN"}
    if row["result"] != "OK":
        return {**out, "state": BAD if row["result"] == "MISMATCH" else WARN, "code": str(row["result"] or "INCOMPLETE")}
    if out["age_seconds"] is None or out["age_seconds"] > RECONCILE_OLD_S:
        return {**out, "state": UNKNOWN, "code": "OLD_RESULT"}
    return {**out, "state": OK, "code": "MATCHED"}


_last_daily: dict[str, tuple[int, str | None]] = {}  # price file -> (mtime_ns, last bar date), so a poll re-reads only changed files


def _last_daily_date(symbol: str) -> str | None:
    path = data.cache_path(symbol)
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    hit = _last_daily.get(str(path))
    if hit is None or hit[0] != mtime:
        bars = data.load(symbol)
        hit = _last_daily[str(path)] = (mtime, bars[-1].d.isoformat() if bars else None)
    return hit[1]


def _prices_check(conn: sqlite3.Connection, cfg: Mapping, now_utc: dt.datetime) -> dict:
    row = conn.execute("SELECT MAX(updated_utc) AS fetched, MAX(bar_utc) AS bar FROM mtf_bars WHERE timeframe = '5m'").fetchone()
    expected = calendar.latest_closed_session(now_utc, DAILY_BARS_GRACE_MIN).isoformat()
    symbols = release_guard.filter_allowed(e.symbol for e in cfg.get("etfs") or [])
    dates = {s: _last_daily_date(s) for s in symbols}
    behind = sorted(s for s, d in dates.items() if d is None or d < expected)
    out = {
        "fetched_utc": row["fetched"],
        "age_seconds": _age(now_utc, row["fetched"]),
        "newest_bar_utc": row["bar"],
        "bar_age_seconds": _age(now_utc, row["bar"]),  # shown only: how late the feed's bars are
        "daily_expected": expected,
        "daily_behind": behind,
    }
    late_daily = {**out, "state": WARN, "code": "DAILY_BEHIND"}
    s = calendar.session_info(now_utc)
    if s["session"] != "RTH":
        return late_daily if behind else {**out, "state": IDLE, "code": "MARKET_CLOSED"}
    if (now_utc - settings.parse_utc(s["rth_open_utc"])).total_seconds() < PRICES_OLD_S:
        return late_daily if behind else {**out, "state": OK, "code": "JUST_OPENED"}
    if out["age_seconds"] is None or out["age_seconds"] > PRICES_OLD_S:
        return {**out, "state": BAD, "code": "STALE"}
    return late_daily if behind else {**out, "state": OK, "code": "FRESH"}


_LIVE_RUN = "is_replay = 0 AND COALESCE(trigger_source, '') != ?"


def _ai_check(conn: sqlite3.Connection, cfg: Mapping, now_utc: dt.datetime) -> dict:
    rows = conn.execute(
        f"SELECT research_id, trigger_type, status, started_utc, completed_utc, errors_json FROM research_runs WHERE {_LIVE_RUN} "
        "ORDER BY started_utc DESC LIMIT 20",
        (store_mod.BACKFILL_TRIGGER_SOURCE,),
    ).fetchall()
    if not rows:
        return {"state": IDLE, "code": "NO_RUN"}
    last = rows[0]
    stamp = last["completed_utc"] or last["started_utc"]
    out = {
        "research_id": last["research_id"],
        "trigger_type": last["trigger_type"],
        "last_status": last["status"],
        "last_run_utc": stamp,
        "age_seconds": _age(now_utc, stamp),
        "last_error": None,
        "failures_in_a_row": 0,
    }
    if last["status"] == "RUNNING":
        overdue = (_age(now_utc, last["started_utc"]) or 0) > agent.stale_cutoff_seconds(cfg)
        return {**out, "state": WARN if overdue else OK, "code": "OVERDUE" if overdue else "RUNNING"}
    for r in rows:
        if r["status"] not in RUN_PROBLEMS:
            break
        out["failures_in_a_row"] += 1
    if out["failures_in_a_row"]:
        errors = _json(last["errors_json"], [])
        out["last_error"] = _clip(errors[0]) if errors else None
        return {**out, "state": BAD if out["failures_in_a_row"] >= 3 else WARN, "code": "LAST_RUN_FAILED"}
    return {**out, "state": OK, "code": "LAST_RUN_OK"}


def _open_readonly(store: store_mod.DeskStore) -> sqlite3.Connection:
    """An own read-only connection: it proves that the file can be read and does not wait for another request's lock."""
    conn = sqlite3.connect(f"{store.db_path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    return conn


def build_status(store: store_mod.DeskStore, cfg: Mapping, now_utc: dt.datetime) -> dict:
    checks: list[dict] = []

    def add(name: str, fn: Callable[[], dict]) -> None:
        try:
            checks.append({"id": name, **fn()})
        except Exception as exc:
            logger.warning("status check %s failed", name, exc_info=True)
            checks.append({"id": name, "state": BAD if name == "database" else UNKNOWN, "code": "CHECK_FAILED", "error": type(exc).__name__})

    def database() -> dict:
        n = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0]
        return {"state": OK if n else BAD, "code": "READABLE" if n else "EMPTY"}

    try:
        conn = _open_readonly(store)
    except (sqlite3.Error, OSError, ValueError) as exc:
        checks = [{"id": "database", "state": BAD, "code": "UNREADABLE", "error": type(exc).__name__}]
    else:
        with contextlib.closing(conn):
            add("database", database)
            add("worker", lambda: _worker_check(conn, now_utc))
            add("broker", lambda: _broker_check(conn, now_utc))
            add("reconcile", lambda: _reconcile_check(store, conn, now_utc))
            add("prices", lambda: _prices_check(conn, cfg, now_utc))
            add("ai", lambda: _ai_check(conn, cfg, now_utc))
    overall = max((c["state"] for c in checks), key=_SEVERITY.__getitem__)
    return release_guard.scrub(
        {"checked_utc": _iso(now_utc), "overall": OK if overall == IDLE else overall, "market": _market(now_utc), "checks": checks}
    )


# ------------------------------------------------------------------ triggers


def _dec(raw: object) -> Decimal | None:
    try:
        d = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _watch_level(watch: Mapping, bars: list[dict]) -> tuple[str | None, Decimal | None]:
    """(kind, price) of the line this watch waits for; (None, None) when it does not wait for a price line."""
    cond, tf = str(watch["condition"]).upper(), str(watch["timeframe"]).lower()
    if watch.get("target_price") is not None and cond in ("CLOSE_ABOVE", "CLOSE_BELOW", "BREAK_HIGH", "BREAK_LOW"):
        return "TARGET", _dec(watch["target_price"])
    if cond == "RECLAIM_VWAP" and tf != "1d":
        return "VWAP", _dec(mtf.vwap_series(bars)[-1]) if bars else None
    if cond == "RECLAIM_SMA20":
        return "SMA20", _dec(mtf.sma_series([Decimal(str(b["close"])) for b in bars], 20)[-1]) if bars else None
    return None, None


def _watch_row(watch: dict, store: store_mod.DeskStore, market_data, market: Mapping, now_utc: dt.datetime) -> dict:
    sym, tf = str(watch["symbol"]).upper(), str(watch["timeframe"]).lower()
    ny_day = now_utc.astimezone(settings.NY).date()
    if tf == "1d":
        bars = mtf.daily_to_dicts(market_data.get_daily_bars(sym, as_of_date=ny_day))
    else:
        bars = store.get_mtf_bars(sym, tf, as_of_utc=now_utc, limit=WATCH_BARS)
    last = bars[-1] if bars else {}
    price = _dec(last.get("close"))
    kind, level = _watch_level(watch, bars)
    keep = (
        "watch_id",
        "symbol",
        "timeframe",
        "condition",
        "target_price",
        "target_pct",
        "min_vol_ratio",
        "note",
        "source_research_id",
        "created_utc",
        "expires_utc",
    )
    paused = tf != "1d" and market["session"] != "RTH"  # the worker checks 5m and 1h watches in regular hours only
    bar_utc = last.get("bar_utc")
    move = None
    if str(watch["condition"]).upper() == "PCT_MOVE" and len(bars) > 1 and price and (prev := _dec(bars[-2]["close"])):
        move = str(((price / prev - 1) * _D100).quantize(_Q2))
    return {
        **{k: watch.get(k) for k in keep},
        "last_price": str(price) if price is not None else None,
        "last_bar": bar_utc or last.get("date"),
        "bar_from_today": settings.parse_utc(bar_utc).astimezone(settings.NY).date() == ny_day if bar_utc else None,
        "level_kind": kind,
        "level_price": str(level.quantize(_Q2)) if level is not None else None,
        # signed: + the price has to rise to the line, - it has to fall
        "distance_pct": str(((level / price - 1) * _D100).quantize(_Q2)) if level is not None and price else None,
        "move_pct": move,
        "paused": paused,
        "expires_before_open": paused and settings.parse_utc(watch["expires_utc"]) <= settings.parse_utc(market["next_rth_open_utc"]),
    }


def _watches(store: store_mod.DeskStore, market_data, market: Mapping, now_utc: dt.datetime) -> list[dict]:
    active = [
        w
        for w in store.list_kline_watches(status="ACTIVE", limit=50)
        if settings.parse_utc(w["expires_utc"]) > now_utc and not release_guard.is_excluded(w["symbol"])
    ]
    rows = [_watch_row(w, store, market_data, market, now_utc) for w in active]
    return sorted(rows, key=lambda r: abs(Decimal(r["distance_pct"])) if r["distance_pct"] else Decimal("Infinity"))


def _held(store: store_mod.DeskStore) -> set[str]:
    """Funds held according to the last connected broker snapshot or the desk's own open positions (worker._held_symbols)."""
    snap = store.latest_holdings_snapshot()
    qty = store_mod.snapshot_stk_quantities(snap) if snap and snap.get("connection_status") == "CONNECTED" else None
    held = {s for s, q in (qty or {}).items() if not isinstance(q, Decimal) or q != 0}
    return held | {str(e["symbol"]).upper() for e in store.list_position_epochs() if not e.get("closed_utc")}


def _coming_reviews(pol: Mapping, store: store_mod.DeskStore, now_utc: dt.datetime, cutoff: float) -> list[tuple[str, dt.datetime, bool]]:
    """(slot, time, already due) of the reviews from now on: one that is due but not queued yet, then the next two."""
    out = []
    slot = trigger_gate.due_slot(pol, now_utc, cutoff)
    if slot and not store.has_event_key(f"review:{slot}"):
        out.append((slot, dt.datetime.strptime(slot, "%Y-%m-%d %H:%M").replace(tzinfo=settings.NY), True))
    day = now_utc.astimezone(settings.NY).date()
    for d in (day + dt.timedelta(days=i) for i in range(10)):
        for t in pol["times"]:
            at = dt.datetime.combine(d, t, settings.NY)
            slot = f"{d.isoformat()} {t:%H:%M}"
            if at > now_utc and trigger_gate.due_slot(pol, at.astimezone(dt.timezone.utc), cutoff) == slot:
                out.append((slot, at, False))
        if len(out) >= 2:
            break
    return out


def _held_back(store: store_mod.DeskStore, cfg: Mapping, now_utc: dt.datetime) -> dict:
    """The signals the next hourly review will read, by the gate's own rules, and when it runs."""
    pol = trigger_gate.policy(cfg)
    if pol is None:
        return {"policy_on": False, "count": 0, "items": [], "review": None}
    held = _held(store)
    last = store.last_scheduled_review_utc()
    official = {str(s).strip().lower() for s in (cfg.get("llm") or {}).get("high_impact_sources") or []}
    # Not gated yet but about to be (the worker does it within seconds; while it is off, they stay PENDING).
    pending = [e for e in store.pending_gate_candidates() if trigger_gate.gate_reason(e, held, official)]

    def shown_at(at: dt.datetime) -> dict:
        since = at - trigger_gate.MAX_SIGNAL_AGE
        gated = store.gated_events_since(max(since, last) if last else since)
        events = sorted([*pending, *gated], key=lambda e: e["received_utc"], reverse=True)
        return trigger_gate.digest(events, at, pol["digest_items"], pol["digest_age"])

    cutoff = float((cfg.get("execution") or {}).get("new_position_cutoff_minutes", 30))
    now_shown = shown_at(now_utc)
    review, shown = None, now_shown
    for slot, at, due in _coming_reviews(pol, store, now_utc, cutoff):
        shown = now_shown if due else shown_at(at.astimezone(dt.timezone.utc))
        review = {"slot_et": slot, "due_utc": _iso(at), "due_now": due, "will_run": bool(shown["items"] or held)}
        if review["will_run"] or not due:  # one that is due with nothing to read is not queued: show the next one
            break
    now_count = len(now_shown["items"]) + now_shown["not_shown"]
    count = len(shown["items"]) + shown["not_shown"]
    # Ages in the digest are counted at the review's own time; the page wants them as of now.
    wait_min = 0 if review is None or review["due_now"] else int((settings.parse_utc(review["due_utc"]) - now_utc).total_seconds() // 60)
    return {
        "policy_on": True,
        "count": count,
        "too_old_by_then": max(0, now_count - count),
        "not_shown": shown["not_shown"],
        "items": [{**i, "age_minutes": max(0, i["age_minutes"] - wait_min)} for i in shown["items"]],
        "review": review,
        "last_review_utc": _iso(last) if last else None,
        "held_symbols": sorted(held),
        "pending_ids": [e["event_id"] for e in pending],
    }


def _marks(n: int) -> str:
    return ",".join("?" * n)


def _outcome(event: Mapping, run: Mapping | None, checks: list[dict], orders: list[dict]) -> dict:
    """How one trigger ended: code, the trade decisions with what became of each, and the reason in the desk's own words."""
    if run is None:
        code = {"PENDING": "QUEUED", "PROCESSING": "RUNNING", "DEFERRED_TO_RTH": "DEFERRED", "FAILED": "FAILED"}.get(event["status"], "NO_RUN")
        return {"code": code, "trades": [], "reason": _clip(event["error"]) or None}
    errors = _json(run["errors_json"], [])
    if run["status"] == "RUNNING":
        return {"code": "RUNNING", "trades": [], "reason": None}
    if run["status"] in RUN_PROBLEMS:
        return {
            "code": "FAILED",
            "status": run["status"],
            "trades": [],
            "reason": _clip(errors[0] if errors else run["no_trade_reason"] or event["error"]) or None,
        }
    trades = []
    for d in _json(run["decisions_json"], []):
        sym, action = str(d.get("symbol") or "").upper(), d.get("action")
        blocked = _clip(d.get("blocked_reason"))
        if action not in ("BUY", "SELL") and not blocked:
            continue
        order = next((o for o in orders if o["symbol"] == sym), None)
        check = next((c for c in checks if c["symbol"] == sym), None)
        if order and order["status"] not in DEAD_ORDER_STATUSES:
            state, reason = "ORDERED", None
        elif order:
            state, reason = "REFUSED", "; ".join(map(str, _json(order["messages_json"], [])))
        elif blocked:
            state, reason = "REFUSED", blocked
        elif check and check["decision_status"] == "DEFERRED":
            state, reason = "DEFERRED", "; ".join(map(str, _json(check["reasons_json"], [])))
        else:
            state, reason = "REFUSED", "; ".join(map(str, _json(check["reasons_json"], []))) if check else ""
        trades.append(
            {"symbol": sym, "action": action, "state": state, "order_status": order["status"] if order else None, "reason": _clip(reason) or None}
        )
    states = {t["state"] for t in trades}
    code = next((s for s in ("ORDERED", "DEFERRED", "REFUSED") if s in states), "HOLD")
    return {"code": code, "trades": trades, "reason": _clip(run["no_trade_reason"] or run["market_view"]) or None}


def _latest(conn: sqlite3.Connection, now_utc: dt.datetime, held_ids: set[str], limit: int) -> list[dict]:
    """Newest triggers that reached (or are about to reach) the AI, with their outcome. Signals held back or skipped are not here."""
    events = [
        e
        for e in conn.execute(
            "SELECT event_id, event_type, source, received_utc, symbols_json, headline, status, error FROM events "
            "WHERE replay_mode = 0 AND status != 'EXPIRED_BACKLOG' AND source != ? ORDER BY received_utc DESC, rowid DESC LIMIT ?",
            (store_mod.BACKFILL_TRIGGER_SOURCE, limit + len(held_ids)),
        )
        if e["event_id"] not in held_ids
    ][:limit]
    runs: dict[str, sqlite3.Row] = {}
    ids = [e["event_id"] for e in events]
    for r in conn.execute(f"SELECT * FROM research_runs WHERE is_replay = 0 AND event_id IN ({_marks(len(ids))}) ORDER BY started_utc", ids):
        runs[r["event_id"]] = r
    rids = [r["research_id"] for r in runs.values()]
    by_run: dict[str, dict[str, list]] = {rid: {"risk_checks": [], "orders": []} for rid in rids}
    for table in ("risk_checks", "orders"):
        for r in conn.execute(f"SELECT * FROM {table} WHERE research_id IN ({_marks(len(rids))})", rids):
            by_run[r["research_id"]][table].append(r)
    out = []
    for e in events:
        run = runs.get(e["event_id"])
        rel = by_run[run["research_id"]] if run else {"risk_checks": [], "orders": []}
        out.append(
            {
                "event_id": e["event_id"],
                "event_type": e["event_type"],
                "source": e["source"],
                "received_utc": e["received_utc"],
                "age_seconds": _age(now_utc, e["received_utc"]),
                "symbols": release_guard.filter_allowed(_json(e["symbols_json"], [])),
                "headline": _clip(e["headline"]),
                "research_id": run["research_id"] if run else None,
                "outcome": _outcome(e, run, rel["risk_checks"], rel["orders"]),
            }
        )
    return out


def _running(conn: sqlite3.Connection, cfg: Mapping, now_utc: dt.datetime) -> list[dict]:
    """AI runs in progress. `suspect`: the worker is not alive or the run is past the worker's own cutoff, so it was probably cut off."""
    worker_up = _worker_check(conn, now_utc)["state"] != BAD
    cutoff = agent.stale_cutoff_seconds(cfg)
    rows = conn.execute(
        "SELECT r.research_id, r.event_id, r.trigger_type, r.started_utc, r.model, e.headline, e.symbols_json FROM research_runs r "
        "LEFT JOIN events e ON e.event_id = r.event_id WHERE r.status = 'RUNNING' AND r.is_replay = 0 ORDER BY r.started_utc DESC LIMIT 10"
    ).fetchall()
    out = []
    for r in rows:
        age = _age(now_utc, r["started_utc"])
        out.append(
            {
                "research_id": r["research_id"],
                "event_id": r["event_id"],
                "event_type": r["trigger_type"],
                "started_utc": r["started_utc"],
                "age_seconds": age,
                "symbols": release_guard.filter_allowed(_json(r["symbols_json"], [])),
                "headline": _clip(r["headline"]),
                "suspect": not worker_up or age is None or age > cutoff,
            }
        )
    return out


def build_triggers(store: store_mod.DeskStore, cfg: Mapping, market_data, now_utc: dt.datetime, limit: int = 12) -> dict:
    market = _market(now_utc)
    errors: list[str] = []

    def part(name: str, fn: Callable, default):
        try:
            return fn()
        except Exception:
            logger.warning("trigger view part %s failed", name, exc_info=True)
            errors.append(name)
            return default

    held_back = part("held_back", lambda: _held_back(store, cfg, now_utc), None)
    waiting = set(held_back.pop("pending_ids", ())) if held_back else set()  # still PENDING, but they belong to held_back, not to latest

    def from_db(fn: Callable) -> Callable:
        def run():
            with contextlib.closing(_open_readonly(store)) as conn:
                return fn(conn)

        return run

    latest = part("latest", from_db(lambda conn: _latest(conn, now_utc, waiting, limit)), [])
    return release_guard.scrub(
        {
            "checked_utc": _iso(now_utc),
            "market": market,
            "watches": part("watches", lambda: _watches(store, market_data, market, now_utc), []),
            "held_back": held_back,
            "running": part("running", from_db(lambda conn: _running(conn, cfg, now_utc)), []),
            "latest": latest,
            "errors": errors,
        }
    )
