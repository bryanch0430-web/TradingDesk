"""Downtime exit backfill orchestrator (paper/testing mode only; spec 2026-12-16 sections 5.4-5.9, 5.12).

For one outage: replay the exit rules over the 5m bars of the gap, ask the AI at each missed trigger the question the
live desk would have asked (as of that moment, nothing later), and record simulated exits in `downtime_exits`.

Never trades: no executor, no risk engine, no `orders` / `order_fills` / `position_watermarks` / `risk_checks` rows, no
PENDING `events` row, no K-line watch change. The manual command reads cached bars only; in the worker, missing bars
are fetched only through the worker's own market-data object.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import logging
import threading
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation

from event_desk import agent, calendar, exits, ibkr, llm, release_guard, settings
from event_desk import store as store_mod
from event_desk.backfill_rules import (
    BAR_MINUTES,
    _is_rth_bar,
    backfill_enabled,
    find_triggers,
    initial_peak,
    sell_gate,
    simulated_fill,
)
from event_desk.backfill_state import capture_outage_state
from event_desk.backfill_types import BACKFILL_QUOTE_SOURCE, BackfillContext, Bar, OutageState, PositionState, Trigger
from event_desk.market_data import MarketDataService, Quote, last_closed_session
from event_desk.replay import _ReplayClock

logger = logging.getLogger(__name__)

_STEP = dt.timedelta(minutes=BAR_MINUTES)
_RUN_LOCK = threading.Lock()  # one backfill at a time in this process, so one backfill research at a time
MIN_RESEARCH_SECONDS = 60  # spec 5.8: decision moment = trigger + wall-clock research time, at least 60 s
MARK_SOURCE = "backfill_5m_bar"
# Symbol-level rows (no trigger to key them on): reason_code sentinels; ny_date is the gap start's New York date.
SKIPPED_REASON = "SKIPPED"
NO_DATA_REASON = "NO_DATA"
NO_DATA = "NOT_SIMULATED_NO_DATA"
SUPERSEDED = "SUPERSEDED_BY_LIVE"
RETIRED = "NOT_SIMULATED_RETRIED"  # a NO_DATA sentinel whose symbol had bars on a later run (history only)
ENDED_ELSEWHERE = "EXIT_RECORDED_ELSEWHERE"  # SKIPPED row: this entry's simulated exit is APPLIED in another outage
_FINAL_SELL = ("APPLIED", SUPERSEDED, NO_DATA)  # a SELL row in one of these is never overwritten
# Rulings R21 / R30: only an APPLIED SELL in another outage ends that entry's simulation. A SUPERSEDED_BY_LIVE SELL
# does not: the live desk was back and may have kept the position, so a later outage still simulates its later exits
# (the same trigger is still deduped through other_done).
_ENDED_ELSEWHERE = ("APPLIED",)
# Ruling R22, per gap session: at most this many missing bars at each end, no run of more missing bars inside.
_END_SLACK = 1
_MAX_HOLE = 3
_REASON_ORDER = {"STOP_LOSS": 0, "TRAILING_STOP": 1, "TAKE_PROFIT": 2, "TIME_STOP": 3, "EOD_EXIT": 4}
_NON_VERIFY_TOOLS = frozenset({"get_holdings", "set_kline_watch", "cancel_kline_watch", "list_kline_watches"})  # as risk.py
_SOURCE_RANK = {"ibkr_paper": 0, "alpaca_iex": 1}  # live fetch order; anything else (yfinance) after
_FAILED_RUN = ("FAILED", "TIMEOUT", "INTERRUPTED")
_BAR_LIMIT = 50000
_SELL_ROW_FIELDS = (
    "entry_order_ref",
    "quantity",
    "avg_cost",
    "trigger_utc",
    "decision_utc",
    "research_id",
    "decision",
    "status",
    "fill_utc",
    "fill_price",
    "fill_basis",
    "bars_source",
    "prompt_version",
    "model",
    "source_mode",
)
_CENT = Decimal("0.01")


# ---------------------------------------------------------------- bars


def _to_bar(row: dict) -> Bar | None:
    try:
        return Bar(
            start=settings.parse_utc(row["bar_utc"]),
            o=Decimal(str(row["open"])),
            h=Decimal(str(row["high"])),
            l=Decimal(str(row["low"])),
            c=Decimal(str(row["close"])),
            source=str(row.get("source") or ""),
        )
    except (InvalidOperation, ValueError, TypeError, KeyError):
        return None


class _BarBook:
    """Cached 5m bars per symbol, read once from the store (never a fetcher)."""

    def __init__(self, store: store_mod.DeskStore, gap_end: dt.datetime):
        self._store = store
        self._until = gap_end + dt.timedelta(days=4)  # room for a next-session fill after the gap
        self._cache: dict[str, list[Bar]] = {}

    def bars(self, symbol: str) -> list[Bar]:
        sym = symbol.upper()
        if sym not in self._cache:
            rows = self._store.get_mtf_bars(sym, "5m", as_of_utc=self._until, limit=_BAR_LIMIT)
            self._cache[sym] = sorted((b for b in map(_to_bar, rows) if b is not None), key=lambda b: b.start)
        return self._cache[sym]

    def forget(self, symbol: str) -> None:
        self._cache.pop(symbol.upper(), None)


def _expected_starts(gap_start: dt.datetime, gap_end: dt.datetime) -> list[dt.datetime]:
    """Starts of the RTH 5m bars that lie wholly inside the gap (the bars find_triggers replays)."""
    out: list[dt.datetime] = []
    day = gap_start.astimezone(settings.NY).date()
    last = gap_end.astimezone(settings.NY).date()
    while day <= last:
        if calendar.is_trading_day(day):
            t, close_utc = calendar.session_bounds_utc(day)
            while t + _STEP <= close_utc:
                if t >= gap_start and t + _STEP <= gap_end:
                    out.append(t)
                t += _STEP
        day += dt.timedelta(days=1)
    return out


def _session_starts(gap_start: dt.datetime, gap_end: dt.datetime) -> list[list[dt.datetime]]:
    """_expected_starts split by New York session."""
    out: dict[dt.date, list[dt.datetime]] = {}
    for t in _expected_starts(gap_start, gap_end):
        out.setdefault(t.astimezone(settings.NY).date(), []).append(t)
    return [out[d] for d in sorted(out)]


def _coverage(bars: list[Bar], sessions: list[list[dt.datetime]]) -> tuple[bool, int, int]:
    """(enough, present, expected) over the gap's RTH 5m bars (ruling R22).

    Per session: some bar present, at most _END_SLACK missing at either end, no run of more than _MAX_HOLE missing
    bars; isolated holes are tolerated."""
    have = {b.start for b in bars}
    ok, n_have, n_total = True, 0, 0
    for starts in sessions:
        present = [t in have for t in starts]
        n_total += len(present)
        n_have += sum(present)
        if not present:
            continue
        if not any(present):
            ok = False
            continue
        if present.index(True) > _END_SLACK or present[::-1].index(True) > _END_SLACK:
            ok = False
        run = 0
        for here in present:
            run = 0 if here else run + 1
            if run > _MAX_HOLE:
                ok = False
    return ok, n_have, n_total


def _missing_bars(bars: list[Bar], expected: list[dt.datetime]) -> int:
    have = {b.start for b in bars}
    return sum(1 for t in expected if t not in have)


def _can_fetch(market_data: object) -> bool:
    return any(getattr(market_data, n, None) is not None for n in ("timeframe_fetcher", "fallback_timeframe_fetcher"))


def _bars_source(bars: list[Bar], gap_start: dt.datetime, gap_end: dt.datetime) -> str:
    srcs = {b.source for b in bars if gap_start <= b.start and b.start + _STEP <= gap_end and b.source}
    return ",".join(sorted(srcs, key=lambda s: (_SOURCE_RANK.get(s, 9), s)))


def _by_session(bars: list[Bar]) -> dict[str, list[Bar]]:
    out: dict[str, list[Bar]] = {}
    for b in bars:
        out.setdefault(b.start.astimezone(settings.NY).date().isoformat(), []).append(b)
    return out


def _last_closed_in_session(bars: list[Bar], at: dt.datetime) -> Bar | None:
    """The latest RTH bar of `at`'s New York session that had closed by `at`; None if there is none."""
    day = at.astimezone(settings.NY).date()
    if not calendar.is_trading_day(day):
        return None
    open_utc, close_utc = calendar.session_bounds_utc(day)
    best: Bar | None = None
    for b in bars:
        start = b.start.astimezone(dt.timezone.utc)
        if start >= open_utc and start + _STEP <= min(at, close_utc) and (best is None or start > best.start):
            best = dataclasses.replace(b, start=start)
    return best


def bar_quote(symbol: str, bars: list[Bar], at: dt.datetime) -> Quote | None:
    """The backfill research's quote at `at`: the last 5m bar of that session that had CLOSED by `at`.

    bid = ask = last = that bar's close, stamped at the bar's end (start + 5 min), source BACKFILL_QUOTE_SOURCE, not
    delayed. None when no bar of `at`'s session had closed (an earlier session's close is never served as current)."""
    b = _last_closed_in_session(bars, at)
    if b is None:
        return None
    return Quote(
        symbol=symbol.upper(),
        bid=b.c,
        ask=b.c,
        last=b.c,
        quote_utc=b.start + _STEP,
        source=BACKFILL_QUOTE_SOURCE,
        is_delayed=False,
        available=True,
    )


# ---------------------------------------------------------------- research inputs as of a trigger


def _q2(v: Decimal | None) -> str | None:
    return str(v.quantize(_CENT)) if v is not None else None


def _peak_at(pos: PositionState, start_peak: Decimal, bars: list[Bar], gap_start: dt.datetime, at: dt.datetime) -> Decimal:
    """The in-memory peak known at `at`: the starting peak raised by RTH gap bars already closed by then."""
    pk = start_peak
    for b in bars:
        if b.start >= gap_start and b.start + _STEP <= at and _is_rth_bar(b) and b.h > pk:
            pk = b.h
    return pk


def exit_plan(pos: PositionState, cfg: dict, at: dt.datetime, peak: Decimal | None, mark: Decimal | None) -> dict:
    """exits.position_plan's dict for `pos`, from the pre-outage state and the peak/mark as of `at` only.

    exits.position_plan is not called: it reads the current watermark and latest entry, which may be from after `at`.
    stop_source is inferred (the state keeps the effective stop only): "default" when it equals the default stop."""
    default_stop, tp_pct, _ = exits._exit_params(cfg)
    cost = pos.avg_cost
    stop_pct = pos.stop_pct
    plan: dict = {
        "symbol": pos.symbol,
        "avg_cost": _q2(cost) if cost > 0 else None,
        "stop_pct": stop_pct,
        "stop_source": "default" if stop_pct == default_stop else "decision",
        "take_profit_pct": tp_pct,
    }
    if pos.plan_update and pos.plan_update.get("stop_pct") is not None:
        plan["stop_source"] = exits.PLAN_SOURCE_UPDATE
    if cost > 0:
        s = Decimal(str(stop_pct)) / Decimal(100)
        plan["stop_level"] = _q2(cost * (Decimal(1) - s)) if stop_pct > 0 else None
        plan["peak_price"] = _q2(peak)
        plan["trailing_stop_level"] = _q2(peak * (Decimal(1) - s)) if (stop_pct > 0 and peak and peak > cost) else None
        tp = Decimal(str(tp_pct)) / Decimal(100)
        plan["take_profit_level"] = _q2(cost * (Decimal(1) + tp)) if tp_pct > 0 else None
    if pos.entry_order_ref:  # like the monitor: time rules only with a known entry
        max_days = pos.holding_days
        anchor = pos.time_anchor  # an accepted plan update: the time rule counts from its anchor (day 1)
        entry_day = anchor if anchor is not None else pos.entry_utc.astimezone(settings.NY).date()
        elapsed = exits._trading_days_elapsed(entry_day, at.astimezone(settings.NY).date())
        plan.update(
            {
                "entry_utc": pos.entry_utc.isoformat(timespec="seconds"),
                "entry_research_id": pos.entry_research_id or None,
                "holding_days": max_days or None,
                "trading_days_held": elapsed,
                "time_stop_due": bool(max_days > 0 and elapsed >= max_days),
            }
        )
        lead = exits._eod_lead_minutes(cfg)
        if max_days > 0 and lead > 0:
            last_day = exits._last_planned_day(pos.entry_utc, max_days) if anchor is None else exits._last_planned_day_from(anchor, max_days)
            start, _ = exits._eod_window(last_day, lead)
            plan["last_planned_day"] = last_day.isoformat()
            plan["exit_by_utc"] = start.isoformat(timespec="seconds") if pos.entry_utc < start else None
    if pos.plan_update:  # only when a plan update applied as of the gap start: with none the plan is exactly as before
        plan["plan_source"] = exits.PLAN_SOURCE_UPDATE
        plan["plan_update"] = dict(pos.plan_update)
    if mark is not None and cost > 0:
        plan.update({"mark_price": _q2(mark), "mark_source": MARK_SOURCE, "unrealized_pct": _q2((mark / cost - Decimal(1)) * Decimal(100))})
    return plan


def _event(outage_id: str, trig: Trigger, pos: PositionState) -> dict:
    """The POSITION_EXIT event the live exit monitor would have enqueued; built in memory, never inserted."""
    ts = trig.trigger_utc.isoformat(timespec="seconds")
    return {
        "event_id": f"ev_bf_{outage_id}_{trig.symbol}_{trig.reason}_{trig.ny_date}",
        "event_type": "POSITION_EXIT",
        "source": store_mod.BACKFILL_TRIGGER_SOURCE,
        "published_utc": ts,
        "received_utc": ts,
        "market_session": calendar.session_info(trig.trigger_utc)["session"],
        "symbols": [trig.symbol],
        "headline": f"[風控出場 {trig.reason}] {trig.symbol}: {trig.detail}"[:300],
        "payload": {
            "symbol": trig.symbol,
            "reason_code": trig.reason,
            "detail": trig.detail,
            "quantity": str(pos.qty),
            "avg_cost": str(pos.avg_cost),
            "peak_price": str(trig.peak) if trig.peak is not None else None,
            "mark_price": str(trig.mark_price) if trig.mark_price is not None else None,
            "mark_source": MARK_SOURCE,
            "entry_order_ref": pos.entry_order_ref or None,
            "entry_research_id": pos.entry_research_id or None,
        },
        "status": "PROCESSING",
        "replay_mode": True,
    }


def _fixture(snapshot: dict, at: dt.datetime, removed: set[str]) -> dict:
    """The pre-outage holdings snapshot as of `at`, without symbols already simulated-sold."""
    positions = [p for p in snapshot.get("positions") or [] if str(p.get("symbol") or "").upper() not in removed]
    return {**snapshot, "taken_utc": at.isoformat(timespec="seconds"), "positions": positions}


# ---------------------------------------------------------------- one research


@dataclasses.dataclass
class _Run:
    trig: Trigger
    research_id: str | None
    status: str
    decisions: list[dict]
    errors: list[str]
    tools_used: int
    decision_utc: dt.datetime
    model: str
    prompt_version: str


def _hard_errors(errors: list[str]) -> list[str]:
    return [e for e in errors if not str(e).startswith("note:")]


def _sell_qty(decision: dict, held: Decimal) -> Decimal:
    """Ruling R15: proposed_qty when given and > 0, else all held; never more than held."""
    try:
        prop = Decimal(str(decision.get("proposed_qty"))) if decision.get("proposed_qty") is not None else None
    except InvalidOperation:
        prop = None
    want = prop if (prop is not None and prop > 0) else held
    return min(want, held)


# ---------------------------------------------------------------- orchestrator


def _fail_leftover_backfill_runs(store: store_mod.DeskStore, now: dt.datetime) -> int:
    """Mark RUNNING research runs tagged downtime_backfill FAILED (a hard kill leaves them RUNNING; the stale-run
    recovery skips them on purpose). store.py has no method for this yet, so this is one narrow UPDATE on that tag."""
    now_s = now.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    with store._lock:
        cur = store._conn.execute(
            """
            UPDATE research_runs
            SET status = 'FAILED', completed_utc = COALESCE(completed_utc, ?),
                no_trade_reason = COALESCE(no_trade_reason, ?)
            WHERE status = 'RUNNING' AND trigger_source = ?
            """,
            (now_s, "downtime backfill run left unfinished; marked FAILED by the next backfill", store_mod.BACKFILL_TRIGGER_SOURCE),
        )
    return int(cur.rowcount or 0)


def _row_view(r: dict) -> dict:
    return {
        "symbol": r["symbol"],
        "reason": r["reason_code"],
        "status": r["status"],
        "decision": r.get("decision"),
        "fill_price": r.get("fill_price"),
        "fill_basis": r.get("fill_basis"),
    }


def _outage_rows(store: store_mod.DeskStore, outage_id: str) -> list[dict]:
    return [r for r in store.list_downtime_exits() if r["outage_id"] == outage_id]


def _outage_statuses(store: store_mod.DeskStore) -> dict[str, str]:
    """outage_id -> status. Read-only; store.py has no getter for it yet."""
    with store._lock:
        rows = store._conn.execute("SELECT outage_id, status FROM downtime_outages").fetchall()
    return {r["outage_id"]: r["status"] for r in rows}


def _retryable(row: dict) -> bool:
    """A research that failed (ruling R22): re-researched on a re-run and its row updated in place."""
    return row["status"] == "NO_DECISION" and row.get("decision") == "FAILED"


def run_backfill(
    *,
    store: store_mod.DeskStore,
    cfg: dict,
    market_data: MarketDataService,
    caller_factory: Callable[..., Callable],
    state: OutageState,
    clock: Callable[[], dt.datetime] = settings.utcnow,
    dry_run: bool = False,
    out: Callable[[str], None] | None = None,
) -> dict:
    """Simulate the exits missed during one outage. Returns {"outage_id", "status", "rows": [...]}.

    status: DISABLED (gate off: nothing read or written), DRY_RUN (triggers printed, nothing written), NOTHING_TO_DO,
    DONE, PARTIAL (a symbol without bars, or a research that failed) or FAILED (unexpected error)."""
    oid = state.outage_id
    if not backfill_enabled(cfg):
        logger.info("downtime backfill %s: disabled (needs [downtime_backfill] enabled on the paper port)", oid)
        return {"outage_id": oid, "status": "DISABLED", "rows": []}
    with _RUN_LOCK:
        if dry_run:
            return _Backfill(store, cfg, market_data, caller_factory, state, clock, True, out).dry_run()
        job = _Backfill(store, cfg, market_data, caller_factory, state, clock, False, out)
        try:
            return job.run()
        except Exception as exc:  # noqa: BLE001 - the outage must never stay RUNNING
            logger.exception("downtime backfill %s failed", oid)
            job.set_outage("FAILED", f"{type(exc).__name__}: {str(exc)[:300]}")
            return {"outage_id": oid, "status": "FAILED", "rows": [_row_view(r) for r in _outage_rows(store, oid)]}


class _Backfill:
    def __init__(self, store, cfg, market_data, caller_factory, state: OutageState, clock, dry_run: bool, out):
        self.store = store
        self.cfg = cfg
        self.md = market_data
        self.caller_factory = caller_factory
        self.state = state
        self.clock = clock
        self.dry = dry_run
        self.out = out or (lambda _s: None)
        self.oid = state.outage_id
        self.gap_start = state.gap_start.astimezone(dt.timezone.utc)
        self.gap_end = state.gap_end.astimezone(dt.timezone.utc)
        self.book = _BarBook(store, self.gap_end)
        self.gap_day = self.gap_start.astimezone(settings.NY).date().isoformat()
        self._daily: dict[str, list] | None = None
        self.bars_note: dict[str, str] = {}  # symbol -> "bars N/M" when the gap has tolerated holes
        self.other_done: set[tuple[str, str, str]] = set()
        self.ended_elsewhere: dict[str, tuple[dt.datetime | None, str]] = {}  # symbol -> (trigger_utc, outage_id)
        self._load_other_outages()

    def _load_other_outages(self) -> None:
        """Ruling R21: other outages' rows (overlapping gaps) dedupe this one by data, not by outage id.

        A symbol whose same entry already has an APPLIED SELL in any outage is not simulated (ruling R30: a SKIPPED row
        says so); a (symbol, reason, NY date) row of any other outage that did not fail counts as done."""
        statuses = _outage_statuses(self.store)
        for r in self.store.list_downtime_exits():
            if r["outage_id"] == self.oid:
                continue
            if statuses.get(r["outage_id"]) != "FAILED" and r["status"] != RETIRED:
                self.other_done.add((r["symbol"], r["reason_code"], r["ny_date"]))
            if r.get("decision") != "SELL" or r["status"] not in _ENDED_ELSEWHERE:
                continue
            for pos in self.state.positions:
                if pos.symbol == r["symbol"] and self._same_entry(pos, r):
                    when = settings.parse_utc(r["trigger_utc"]) if r.get("trigger_utc") else None
                    prev = self.ended_elsewhere.get(pos.symbol)
                    if prev is None or (when is not None and (prev[0] is None or when < prev[0])):
                        self.ended_elsewhere[pos.symbol] = (when, r["outage_id"])

    @staticmethod
    def _same_entry(pos: PositionState, row: dict) -> bool:
        if pos.entry_order_ref:
            return row.get("entry_order_ref") == pos.entry_order_ref
        # no known entry order: the same position is the one with no entry ref and the same cost
        return not row.get("entry_order_ref") and str(row.get("avg_cost") or "") == str(pos.avg_cost)

    # ---- bookkeeping

    def set_outage(self, status: str, note: str | None = None) -> None:
        self.store.upsert_outage(
            {
                "outage_id": self.oid,
                "gap_start_utc": self.gap_start,
                "gap_end_utc": self.gap_end,
                "detected_utc": self.clock(),
                "basis": self.state.basis,
                "status": status,
                "note": note,
                "updated_utc": self.clock(),
            }
        )

    def _insert(self, row: dict) -> bool:
        row = {"outage_id": self.oid, "created_utc": self.clock(), **row}
        if self.store.insert_downtime_exit(row) is None:
            logger.info("downtime backfill %s: row %s %s %s already recorded", self.oid, row["symbol"], row["reason_code"], row["ny_date"])
            return False
        self._log_row(row)
        return True

    def _record_sell(self, row: dict) -> bool:
        """Insert a SELL row; if its key already holds a row that is not a final SELL (an earlier HOLD / NO_DECISION /
        BLOCKED of the same symbol, reason and date, e.g. a SELL decided in another symbol's later research), update
        that row in place, keeping the earlier outcome in the detail. False if the key holds an APPLIED,
        SUPERSEDED_BY_LIVE or NOT_SIMULATED_NO_DATA SELL."""
        return self._write(row, lambda prev: prev["status"] not in _FINAL_SELL)

    def _write(self, row: dict, may_replace: Callable[[dict], bool]) -> bool:
        """Insert `row`; on an existing key, update that row in place when may_replace(previous row) says so."""
        if self._insert(row):
            return True
        key = (row["symbol"], row["reason_code"], row["ny_date"])
        prev = next((r for r in _outage_rows(self.store, self.oid) if (r["symbol"], r["reason_code"], r["ny_date"]) == key), None)
        if prev is None or not may_replace(prev):
            return False
        fields = {k: row.get(k) for k in _SELL_ROW_FIELDS}
        fields["trigger_detail"] = (
            f"{row.get('trigger_detail') or ''} (earlier {prev.get('decision') or '-'} {prev['status']} at {prev.get('trigger_utc')}, "
            f"research {prev.get('research_id') or '-'})"
        )
        self.store.update_downtime_exit(int(prev["id"]), **fields)
        self._log_row(row)
        return True

    def _log_row(self, row: dict) -> None:
        logger.info(
            "backfill result %s %s status=%s decision=%s basis=%s (outage %s)",
            row["symbol"],
            row["reason_code"],
            row["status"],
            row.get("decision") or "-",
            row.get("fill_basis") or "-",
            self.oid,
        )

    # ---- bars and triggers

    def _ensure_bars(self, sym: str, expected: list[dt.datetime]) -> list[Bar]:
        """Cached 5m bars; in the worker, missing gap bars are fetched through its own market-data fetchers.

        The non-IBKR fallback (Alpaca / yfinance) goes first: it takes no broker lock. The IBKR fetch holds
        PaperExecutor._lock, which live stop and exit orders also need, for up to ~75 s (15 s connect + reqHistoricalData's
        60 s default; fetch_timeframe_bars takes no timeout), so it runs only when the fallback left bars missing.
        Fallback bars never replace a bar already cached (it may be IBKR's)."""
        bars = self.book.bars(sym)
        if not _missing_bars(bars, expected) or self.dry or not _can_fetch(self.md):
            return bars
        sym = release_guard.assert_allowed(sym, context="backfill._ensure_bars")
        for name, keep_cached in (("fallback_timeframe_fetcher", True), ("timeframe_fetcher", False)):
            fetcher = getattr(self.md, name, None)
            if fetcher is None:
                continue
            try:
                res = fetcher(sym, "5m")
            except Exception as exc:  # noqa: BLE001 - a failed fetch leaves the symbol NOT_SIMULATED_NO_DATA
                logger.warning("downtime backfill %s: 5m fetch (%s) for %s failed: %s", self.oid, name, sym, exc)
                continue
            if res is None or not res.available or not res.bars:
                continue
            rows = list(res.bars)
            if keep_cached:
                have = {b.start for b in bars}
                rows = [r for r in rows if (b := _to_bar(r)) is not None and b.start not in have]
            try:
                if rows:
                    self.store.upsert_mtf_bars(sym, "5m", rows, res.source, res.delayed, self.clock())
            except Exception as exc:  # noqa: BLE001 - as a failed fetch: the symbol may end NOT_SIMULATED_NO_DATA
                logger.warning("downtime backfill %s: storing %s 5m bars for %s failed: %s", self.oid, name, sym, exc)
                continue
            self.book.forget(sym)
            bars = self.book.bars(sym)
            if not _missing_bars(bars, expected):
                break
        return bars

    def _plan(self) -> tuple[list[dict], dict[str, PositionState], dict[str, Decimal], list[Trigger]]:
        """(symbol-level rows, simulated positions, their starting peaks, triggers) — reads only."""
        sym_rows: list[dict] = []
        for sym, status in sorted(self.state.skipped.items()):
            sym_rows.append(
                {
                    "symbol": sym,
                    "reason_code": SKIPPED_REASON,
                    "ny_date": self.gap_day,
                    "status": status,
                    "trigger_detail": f"not simulated: {status}",
                    "source_mode": "backfill",
                }
            )
        expected = _expected_starts(self.gap_start, self.gap_end)
        sessions = _session_starts(self.gap_start, self.gap_end)
        positions: dict[str, PositionState] = {}
        peaks: dict[str, Decimal] = {}
        triggers: list[Trigger] = []
        for pos in self.state.positions:
            sym = pos.symbol
            if release_guard.is_excluded(sym) or sym in self.state.skipped:
                continue
            if sym in self.ended_elsewhere:
                when, other = self.ended_elsewhere[sym]
                logger.info("downtime backfill %s: %s not simulated: this entry's exit is already applied in outage %s", self.oid, sym, other)
                sym_rows.append(
                    {
                        "symbol": sym,
                        "reason_code": SKIPPED_REASON,
                        "ny_date": self.gap_day,
                        "status": ENDED_ELSEWHERE,
                        "entry_order_ref": pos.entry_order_ref or None,
                        "quantity": pos.qty,
                        "avg_cost": pos.avg_cost,
                        "trigger_detail": (
                            f"not simulated: this entry's simulated exit is already APPLIED in outage {other}"
                            + (f" (trigger {when.isoformat()})" if when is not None else "")
                        ),
                        "source_mode": "backfill",
                    }
                )
                continue
            bars = self._ensure_bars(sym, expected)
            enough, have, total = _coverage(bars, sessions)
            if have < total:
                self.bars_note[sym] = f"bars {have}/{total}"
            if not enough:
                sym_rows.append(
                    {
                        "symbol": sym,
                        "reason_code": NO_DATA_REASON,
                        "ny_date": self.gap_day,
                        "status": NO_DATA,
                        "entry_order_ref": pos.entry_order_ref or None,
                        "quantity": pos.qty,
                        "avg_cost": pos.avg_cost,
                        "trigger_detail": f"5m bars in the gap: {have} of {total} (bars {have}/{total})",
                        "bars_source": _bars_source(bars, self.gap_start, self.gap_end) or None,
                        "source_mode": "backfill",
                    }
                )
                continue
            positions[sym] = pos
            peaks[sym] = initial_peak(pos, [b for b in bars if b.start < self.gap_start])
            found = find_triggers(pos, bars, gap_start=self.gap_start, gap_end=self.gap_end, cfg=self.cfg, spent=self.state.spent, peak=peaks[sym])
            stop = self.state.stop_at.get(sym)
            triggers.extend(t for t in found if stop is None or t.trigger_utc < stop)
        triggers.sort(key=lambda t: (t.trigger_utc, t.symbol, _REASON_ORDER.get(t.reason, 9)))
        return sym_rows, positions, peaks, triggers

    # ---- dry run

    def dry_run(self) -> dict:
        sym_rows, _positions, _peaks, triggers = self._plan()
        self.out(f"outage {self.oid}: gap {self.gap_start.isoformat()} -> {self.gap_end.isoformat()} ({self.state.basis})")
        for r in sym_rows:
            self.out(f"  {r['symbol']}: {r['status']} ({r.get('trigger_detail') or ''})")
        planned: list[tuple[Trigger, str]] = []
        for t in triggers:
            if self._only_superseded(t):
                planned.append((t, "WOULD_SUPERSEDE"))
                self.out(
                    f"  {t.trigger_utc.isoformat()} {t.symbol} {t.reason} ({t.ny_date}): no research, {SUPERSEDED} "
                    "(a fill could only come after the gap)"
                )
                continue
            planned.append((t, "WOULD_RESEARCH"))
            sess = calendar.session_info(t.trigger_utc)["session"]
            model = llm.select_model(
                self.cfg, trigger_type="POSITION_EXIT", market_session=sess, trigger_source="exit_monitor", exit_reason=t.reason
            )
            self.out(f"  {t.trigger_utc.isoformat()} {t.symbol} {t.reason} ({t.ny_date}): would research (model {model or 'default'})")
        rows = [
            {"symbol": r["symbol"], "reason": r["reason_code"], "status": r["status"], "decision": None, "fill_price": None, "fill_basis": None}
            for r in sym_rows
        ]
        rows += [
            {"symbol": t.symbol, "reason": t.reason, "status": status, "decision": None, "fill_price": None, "fill_basis": None}
            for t, status in planned
        ]
        return {"outage_id": self.oid, "status": "DRY_RUN", "rows": rows}

    # ---- run

    def run(self) -> dict:
        swept = _fail_leftover_backfill_runs(self.store, self.clock())
        if swept:
            logger.warning("downtime backfill: %d unfinished backfill research run(s) marked FAILED", swept)
        logger.info("downtime backfill %s: gap %s -> %s (%s)", self.oid, self.gap_start.isoformat(), self.gap_end.isoformat(), self.state.basis)
        self.set_outage("RUNNING")

        sym_rows, positions, peaks, triggers = self._plan()
        for r in sym_rows:
            self._insert(r)

        existing = _outage_rows(self.store, self.oid)
        for r in existing:  # bars arrived since a NO_DATA sentinel: retire it (kept as history)
            if r["reason_code"] == NO_DATA_REASON and r["status"] == NO_DATA and r["symbol"] in positions:
                self.store.update_downtime_exit(int(r["id"]), status=RETIRED)
                logger.info("downtime backfill %s: %s now has bars; NO_DATA row retired", self.oid, r["symbol"])
        # done: rows of this outage (failed researches are retried) and of other outages that did not fail
        done_keys = {(r["symbol"], r["reason_code"], r["ny_date"]) for r in existing if not _retryable(r)} | self.other_done
        # a symbol stops being simulated after its SELL; sold_at: when an APPLIED SELL removed it from the holdings
        ended = {r["symbol"] for r in existing if r.get("decision") == "SELL" and r["status"] in _FINAL_SELL}
        ended |= set(self.ended_elsewhere)
        sold_at = {r["symbol"]: settings.parse_utc(r["trigger_utc"]) for r in existing if r["status"] == "APPLIED" and r.get("trigger_utc")}
        for sym, (when, _oid) in self.ended_elsewhere.items():
            sold_at.setdefault(sym, when or self.gap_start)
        kill_on = ibkr.KILL_SWITCH.exists()  # its state now; its state at the trigger is unknown (spec 5.7)
        require_tool = bool(self.cfg.get("llm", {}).get("require_tool_before_trade", False))

        groups: dict[dt.datetime, list[Trigger]] = {}
        for t in triggers:
            groups.setdefault(t.trigger_utc, []).append(t)
        for at in sorted(groups):
            # Same-moment triggers all see the same holdings (live runs them in parallel before any fill). Several
            # reasons of one symbol at that moment are researched in rule order, one per round, stopping at its SELL.
            queues: dict[str, list[Trigger]] = {}
            for t in groups[at]:  # already in rule order per symbol
                queues.setdefault(t.symbol, []).append(t)
            removed = {s for s, when in sold_at.items() if when < at}
            fixture = _fixture(self.state.snapshot, at, removed)
            while True:
                todo = self._next_round(queues, ended, done_keys, at)
                if not todo:
                    break
                held = {s: p.qty for s, p in positions.items() if s not in removed}
                ctx = self._context(at, positions, peaks, removed, {t.symbol: t for t in todo})
                runs = []
                for t in todo:  # one research at a time
                    if self._only_superseded(t):  # ruling R30 I1(a): no AI call whose SELL could only be superseded
                        self._record_superseded(t, positions[t.symbol])
                        done_keys.add((t.symbol, t.reason, t.ny_date))
                        continue
                    logger.info("backfill trigger %s %s at %s (outage %s)", t.symbol, t.reason, at.isoformat(), self.oid)
                    runs.append(self._research(t, positions[t.symbol], fixture, ctx))
                if runs:
                    self._resolve(at, runs, positions, held, ended, sold_at, done_keys, kill_on, require_tool)

        rows = [r for r in _outage_rows(self.store, self.oid) if r["status"] != RETIRED]
        if not rows:
            status = "NOTHING_TO_DO"
        elif any(r["status"] == NO_DATA or r.get("decision") == "FAILED" for r in rows):
            status = "PARTIAL"
        else:
            status = "DONE"
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        note = ", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or None
        self.set_outage(status, note)
        logger.info("backfill outage %s status=%s rows=%d (%s)", self.oid, status, len(rows), note or "no rows")
        result = {"outage_id": self.oid, "status": status, "rows": [_row_view(r) for r in rows]}
        self.out(json.dumps(result, ensure_ascii=False, indent=1))
        return result

    def _only_superseded(self, t: Trigger) -> bool:
        """Ruling R30 I1(a): True when even the earliest possible decision (trigger + MIN_RESEARCH_SECONDS) could only
        fill at or after the gap end, by simulated_fill's own rules (next 5m bar open in RTH, next session open outside
        it). A later decision never fills earlier, so any SELL of this research would be SUPERSEDED_BY_LIVE.
        Missing bars (NOT_SIMULATED_NO_DATA) do not count: that research still runs."""
        earliest = t.trigger_utc + dt.timedelta(seconds=MIN_RESEARCH_SECONDS)
        fill, why = simulated_fill(t.trigger_utc, earliest, _by_session(self.book.bars(t.symbol)), self.gap_end)
        return fill is None and why == SUPERSEDED

    def _record_superseded(self, t: Trigger, pos: PositionState) -> None:
        """The row of a trigger not researched because any SELL could only be superseded: decision NONE."""
        note = (
            f"not researched: a SELL decided at or after {(t.trigger_utc + dt.timedelta(seconds=MIN_RESEARCH_SECONDS)).isoformat()} "
            f"could fill only at or after the outage end {self.gap_end.isoformat()}; the live desk was back first"
        )
        row = {
            "symbol": pos.symbol,
            "reason_code": t.reason,
            "ny_date": t.ny_date,
            "entry_order_ref": pos.entry_order_ref or None,
            "quantity": pos.qty,
            "avg_cost": pos.avg_cost,
            "trigger_utc": t.trigger_utc,
            "trigger_detail": "; ".join(x for x in (t.detail, self.bars_note.get(pos.symbol), note) if x),
            "research_id": None,
            "decision": "NONE",
            "status": SUPERSEDED,
            "bars_source": _bars_source(self.book.bars(pos.symbol), self.gap_start, self.gap_end) or None,
            "prompt_version": None,
            "model": None,
            "source_mode": "backfill",
        }
        self._write(row, _retryable)

    def _next_round(self, queues: dict[str, list[Trigger]], ended: set[str], done_keys: set, at: dt.datetime) -> list[Trigger]:
        """The next not-yet-recorded trigger of each symbol still simulated (symbols in name order)."""
        todo: list[Trigger] = []
        for sym in sorted(queues):
            q = queues[sym]
            while q:
                t = q.pop(0)
                if sym in ended:
                    logger.info("downtime backfill %s: %s %s at %s dropped (already sold)", self.oid, sym, t.reason, at.isoformat())
                    q.clear()
                elif (sym, t.reason, t.ny_date) not in done_keys:
                    todo.append(t)
                    break
        return todo

    def _daily_bars(self) -> dict[str, list]:
        """Daily bars of every universe fund and every held symbol, read once through the given market data (cache
        files, no fetcher)."""
        if self._daily is None:
            self._daily = {}
            held = [str(p.get("symbol") or "").upper() for p in self.state.snapshot.get("positions") or []]
            for sym in dict.fromkeys([*(e.symbol for e in self.cfg.get("etfs") or []), *held]):
                if not sym or release_guard.is_excluded(sym):
                    continue
                try:
                    self._daily[sym] = list(self.md.get_daily_bars(sym))
                except Exception as exc:  # noqa: BLE001 - research then sees no daily bars for that symbol
                    logger.warning("downtime backfill %s: daily bars for %s unavailable: %s", self.oid, sym, exc)
                    self._daily[sym] = []
        return self._daily

    def _research_md(self, at: dt.datetime) -> MarketDataService:
        """Cache-only market data for a research as of `at`: no fetcher; daily bars only of sessions closed by then."""
        closed = last_closed_session(at)
        override = {s: [b for b in bars if b.d <= closed] for s, bars in self._daily_bars().items()}
        return MarketDataService(store=self.store, daily_bars_override=override)

    def _context(self, at, positions, peaks, removed, own: dict[str, Trigger]) -> BackfillContext:
        plans: dict[str, dict] = {}
        for sym, pos in positions.items():
            if sym in removed:
                continue
            bars = self.book.bars(sym)
            trig = own.get(sym)
            peak = trig.peak if (trig and trig.peak is not None) else _peak_at(pos, peaks[sym], bars, self.gap_start, at)
            if trig is not None:
                mark = trig.mark_price
            else:
                last = _last_closed_in_session(bars, at)
                mark = last.c if last else None
            plans[sym] = exit_plan(pos, self.cfg, at, peak, mark)

        def quote_fn(sym: str) -> Quote | None:
            return bar_quote(sym, self.book.bars(sym), at)

        return BackfillContext(exit_plans=plans, quote_fn=quote_fn)

    def _research(self, trig: Trigger, pos: PositionState, fixture: dict, ctx: BackfillContext) -> _Run:
        event = _event(self.oid, trig, pos)
        route_args = {"trigger_type": "POSITION_EXIT", "market_session": event["market_session"], "trigger_source": "exit_monitor"}
        model = llm.select_model(self.cfg, **route_args, exit_reason=llm.exit_reason_of(event))
        review_model = llm.select_model(self.cfg, **route_args)  # routing without the time-exit key
        # Outside the try: a caller that cannot be built (no key, provider down) fails the whole outage without writing
        # NO_DECISION rows, so a later run retries these triggers.
        # A time exit whose model differs from the routing without the time-exit key passes that model for the one
        # same-provider retry (llm.make_caller retry_model); every other trigger calls the factory exactly as before.
        caller = self.caller_factory(model) if review_model == model else self.caller_factory(model, retry_model=review_model)
        # A BUY risk review reuses the research caller (as before) unless the time-exit key moved the research to another
        # model: then the review gets a caller on the model it would have had, so it never runs on the time-exit model.
        review_factory = None if review_model == model else (lambda _timeout_s, _m=review_model: self.caller_factory(_m))
        t0 = time.monotonic()
        try:
            res = agent.run_research(
                event=event,
                store=self.store,
                market_data=self._research_md(trig.trigger_utc),
                holdings_snapshot=fixture,
                cfg=self.cfg,
                caller=caller,
                clock=_ReplayClock(trig.trigger_utc),
                is_replay=True,
                backfill=ctx,
                review_caller_factory=review_factory,
            )
        except Exception as exc:  # noqa: BLE001 - run_research marks its own row FAILED, then re-raises
            logger.warning("downtime backfill %s: research for %s %s failed: %s", self.oid, trig.symbol, trig.reason, exc)
            res = {"research_id": None, "status": "FAILED", "decisions": [], "errors": [f"{type(exc).__name__}: {exc}"]}
        elapsed = max(float(MIN_RESEARCH_SECONDS), time.monotonic() - t0)
        tools = [
            tc
            for tc in res.get("tool_calls") or []
            if str(tc.get("status") or "").upper() == "OK" and str(tc.get("tool_name") or "") not in _NON_VERIFY_TOOLS
        ]
        return _Run(
            trig=trig,
            research_id=res.get("research_id"),
            status=str(res.get("status") or "FAILED"),
            decisions=list(res.get("decisions") or []),
            errors=[str(e) for e in res.get("errors") or []],
            tools_used=len(tools),
            decision_utc=trig.trigger_utc + dt.timedelta(seconds=elapsed),
            model=str(res.get("model") or model or ""),
            prompt_version=str(res.get("prompt_version") or agent.PROMPT_VERSION),
        )

    def _resolve(self, at, runs: list[_Run], positions, held, ended, sold_at, done_keys, kill_on, require_tool) -> None:
        """Turn one round's research results (at most one trigger per symbol, same moment) into rows; order-independent.

        Each symbol's SELLs are tried own run first, then the other runs in trigger order; the first that passes the
        gate is simulated, later ones are second SELLs (live would block them as a working SELL). A SELL is keyed on
        the symbol's own trigger in this round, else on the selling run's trigger."""
        own = {r.trig.symbol: r for r in runs}
        sells: dict[str, list[tuple[_Run, dict]]] = {}
        for r in runs:
            for d in r.decisions:
                if str(d.get("action") or "").upper() == "SELL":
                    sells.setdefault(str(d.get("symbol") or "").upper(), []).append((r, d))
        blocked_own: dict[str, str] = {}
        settled: set[str] = set()
        for sym in sorted(sells):
            cands = sorted(sells[sym], key=lambda x: 0 if x[0].trig.symbol == sym else 1)
            for r, d in cands:
                ok, why = sell_gate(
                    symbol=sym,
                    held=held,
                    already_sold=set(sold_at) | ended,
                    tools_used=r.tools_used,
                    require_tool=require_tool,
                    kill_switch_on=kill_on,
                )
                if not ok:
                    if r.trig.symbol == sym:
                        blocked_own[sym] = why
                    logger.info("downtime backfill %s: SELL %s from %s %s blocked: %s", self.oid, sym, r.trig.symbol, r.trig.reason, why)
                    continue
                key_trig = own[sym].trig if sym in own else r.trig
                self._apply_sell(sym, r, d, key_trig, positions[sym], held[sym], ended, sold_at, done_keys)
                settled.add(sym)
                break
        for r in runs:
            sym = r.trig.symbol
            if sym in settled:
                continue
            pos = positions[sym]
            base = self._row_base(r, r.trig, pos)
            if sym in blocked_own:
                row = {**base, "decision": "SELL", "status": "BLOCKED", "trigger_detail": f"{base['trigger_detail']}; BLOCKED: {blocked_own[sym]}"}
            elif r.status in _FAILED_RUN:
                row = {**base, "decision": "FAILED", "status": "NO_DECISION"}
            elif any(str(d.get("symbol") or "").upper() == sym and str(d.get("action") or "").upper() == "HOLD" for d in r.decisions):
                row = {**base, "decision": "HOLD", "status": "HOLD"}
            elif _hard_errors(r.errors) or r.status != "OK":
                row = {**base, "decision": "NONE", "status": "NO_DECISION"}
            else:
                row = {**base, "decision": "HOLD", "status": "HOLD"}  # no SELL: the AI kept the position
            self._write(row, _retryable)
            done_keys.add((sym, r.trig.reason, r.trig.ny_date))

    def _row_base(self, r: _Run, key_trig: Trigger, pos: PositionState) -> dict:
        return {
            "symbol": pos.symbol,
            "reason_code": key_trig.reason,
            "ny_date": key_trig.ny_date,
            "entry_order_ref": pos.entry_order_ref or None,
            "quantity": pos.qty,
            "avg_cost": pos.avg_cost,
            "trigger_utc": key_trig.trigger_utc,
            "decision_utc": r.decision_utc,
            "trigger_detail": "; ".join(x for x in (key_trig.detail, self.bars_note.get(pos.symbol)) if x),
            "research_id": r.research_id,
            "bars_source": _bars_source(self.book.bars(pos.symbol), self.gap_start, self.gap_end) or None,
            "prompt_version": r.prompt_version,
            "model": r.model,
            "source_mode": "backfill",
        }

    def _apply_sell(self, sym, r: _Run, decision: dict, key_trig: Trigger, pos, held_qty, ended, sold_at, done_keys) -> None:
        qty = _sell_qty(decision, held_qty)
        fill, why = simulated_fill(key_trig.trigger_utc, r.decision_utc, _by_session(self.book.bars(sym)), self.gap_end)
        if fill is not None and fill.fill_utc < r.decision_utc:
            raise ValueError(f"simulated fill {fill.fill_utc.isoformat()} precedes decision_utc {r.decision_utc.isoformat()}")
        stop = self.state.stop_at.get(sym)
        if fill is not None and stop is not None and fill.fill_utc >= stop:
            fill, why = None, SUPERSEDED  # a real fill came first: the real result stands
        row = {**self._row_base(r, key_trig, pos), "quantity": qty, "decision": "SELL"}
        if r.trig.symbol != sym:
            row["trigger_detail"] = f"SELL decided in the {r.trig.symbol} {r.trig.reason} research; {row['trigger_detail']}"
        if fill is not None:
            row.update({"status": "APPLIED", "fill_utc": fill.fill_utc, "fill_price": fill.price, "fill_basis": fill.basis})
        else:
            row.update({"status": why or NO_DATA, "fill_utc": None, "fill_price": None, "fill_basis": None})
        if not self._record_sell(row):
            logger.warning("downtime backfill %s: SELL %s not recorded (key already holds a SELL)", self.oid, sym)
            return
        if fill is not None:
            sold_at[sym] = key_trig.trigger_utc
        ended.add(sym)
        done_keys.add((sym, key_trig.reason, key_trig.ny_date))


# ---------------------------------------------------------------- CLI

_USAGE = "usage: python -m event_desk backfill --from=<utc> --to=<utc> [--dry-run] [--force]"


def _parse_args(argv: list[str]) -> tuple[dt.datetime, dt.datetime, bool, bool] | None:
    from_s = to_s = None
    dry = force = False
    for a in argv:
        if a.startswith("--from="):
            from_s = a.split("=", 1)[1]
        elif a.startswith("--to="):
            to_s = a.split("=", 1)[1]
        elif a == "--dry-run":
            dry = True
        elif a == "--force":
            force = True
        else:
            return None
    if not from_s or not to_s:
        return None
    try:
        start, end = settings.parse_utc(from_s), settings.parse_utc(to_s)
    except (ValueError, TypeError):
        return None
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        return None
    return start.astimezone(dt.timezone.utc), end.astimezone(dt.timezone.utc), dry, force


def _uptime_inside(store: store_mod.DeskStore, start: dt.datetime, end: dt.datetime) -> str:
    """What says the desk was up strictly inside (start, end): CONNECTED ibkr_paper snapshots and the heartbeat
    (its last connected poll). Empty when nothing does; an unreadable heartbeat counts as up-time (fail closed)."""
    parts: list[str] = []
    snaps = store.connected_snapshot_times_inside(start, end)
    if snaps:
        parts.append(
            f"{len(snaps)} CONNECTED ibkr_paper snapshot(s) inside it, first {snaps[0].isoformat()}, last {snaps[-1].isoformat()}"
        )
    try:
        hb = store.get_heartbeat()
    except Exception as exc:  # noqa: BLE001 - unreadable: refuse rather than guess
        parts.append(f"desk heartbeat unreadable ({type(exc).__name__})")
    else:
        if hb is not None and start < hb < end:
            parts.append(f"desk heartbeat (last connected poll) at {hb.isoformat()}")
    return "; ".join(parts)


def backfill_cmd(argv: list[str], out=print) -> int:
    """`backfill --from=<utc> --to=<utc> [--dry-run] [--force]`: simulate the exits missed in that window (cache-only).

    Reads cached bars only and never opens an IBKR connection or builds an executor (the live worker owns the
    gateway): missing bars give NOT_SIMULATED_NO_DATA. The model caller is built only when a research actually runs.
    A window the desk was up in (a CONNECTED snapshot or the heartbeat strictly inside it) is refused with exit 2 unless
    --force: simulating over up-time can sell, at the next open, a position the live desk chose to keep. --dry-run
    prints the overlap and goes on (it writes nothing)."""
    parsed = _parse_args(argv)
    if parsed is None:
        out(_USAGE)
        return 2
    gap_start, gap_end, dry, force = parsed
    cfg = settings.load()
    settings.ensure_dirs()
    from event_desk import worker as worker_mod  # lazy: worker imports this module

    worker_mod.configure_logging()  # as the worker and API commands: the INFO lines go to logs/desk/worker.log
    with store_mod.DeskStore(settings.DB_PATH) as store:
        overlap = _uptime_inside(store, gap_start, gap_end)
        if overlap and not (dry or force):
            out(
                f"refused: the desk was up inside {gap_start.isoformat()} -> {gap_end.isoformat()}: {overlap}. "
                "A backfill over up-time can sell a position the live desk kept. Check the window; pass --force to run anyway."
            )
            return 2
        if overlap:
            out(f"warning: the window overlaps up-time: {overlap} ({'--force' if force else 'dry run, nothing written'})")
        state = capture_outage_state(store, cfg, gap_start=gap_start, gap_end=gap_end, basis="manual")
        market_data = MarketDataService(store=store)  # no fetcher: cached 5m bars and daily bar files only

        def caller_factory(model: str, retry_model: str | None = None):
            return llm.make_caller(cfg, model_override=model or None, retry_model=retry_model or None, failover_classes=llm.RESEARCH_FAILOVER)

        res = run_backfill(
            store=store, cfg=cfg, market_data=market_data, caller_factory=caller_factory, state=state, dry_run=dry, out=out if dry else None
        )
        out(json.dumps(res, ensure_ascii=False, indent=1))
    return 1 if res["status"] in ("DISABLED", "FAILED") else 0
