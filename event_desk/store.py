"""Durable SQLite event, research, risk, order, fill, and market-data store for desk."""

from __future__ import annotations

import datetime as dt
import functools
import hashlib
import json
import logging
import sqlite3
import threading
import uuid
from collections.abc import Callable, Mapping
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from event_desk import (
    authz,
    backup,
    buy_caps_wiring,
    exit_incident,
    lease,
    ledger,
    order_state,
    positions,
    practice,
    release_guard,
    settings,
    sqlite_guard,
    trigger_gate,
)
from event_desk import commission as commission_mod

logger = logging.getLogger(__name__)
SCHEMA_VERSION = 5

# CANCEL_REQUESTED (schema v2) is active: a cancel in flight keeps its cash / share reservation until the broker
# confirms a terminal state (order_state.py).
ACTIVE_ORDER_STATUSES = ("PENDING_SEND", "PRE_SUBMITTED", "SUBMITTED", "PARTIALLY_FILLED", "PENDING_RECONCILE", "CANCEL_REQUESTED")
TERMINAL_ORDER_STATUSES = ("FILLED", "CANCELLED", "REJECTED", "RECONCILE_NOT_FOUND", "BLOCKED", "EXPIRED")

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    published_utc TEXT,
    received_utc TEXT NOT NULL,
    market_session TEXT NOT NULL,
    symbols_json TEXT NOT NULL,
    headline TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    deferred_until_utc TEXT,
    replay_mode INTEGER NOT NULL DEFAULT 0,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_status ON events(status, received_utc);

CREATE TABLE IF NOT EXISTS news_items (
    news_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    transport TEXT NOT NULL DEFAULT 'poll',
    published_utc TEXT,
    received_utc TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    url TEXT NOT NULL,
    raw_tickers_json TEXT NOT NULL,
    mapped_etfs_json TEXT NOT NULL,
    match_reasons_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_news_received ON news_items(received_utc);

CREATE TABLE IF NOT EXISTS research_runs (
    research_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    trigger_type TEXT NOT NULL,
    trigger_source TEXT NOT NULL,
    as_of_utc TEXT NOT NULL,
    started_utc TEXT NOT NULL,
    completed_utc TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    status TEXT NOT NULL,
    market_view TEXT NOT NULL DEFAULT '',
    no_trade_reason TEXT,
    target_symbols_json TEXT NOT NULL DEFAULT '[]',
    decisions_json TEXT NOT NULL DEFAULT '[]',
    errors_json TEXT NOT NULL DEFAULT '[]',
    trigger_snapshot_json TEXT NOT NULL,
    holdings_snapshot_json TEXT NOT NULL,
    is_replay INTEGER NOT NULL DEFAULT 0,
    parent_research_id TEXT,
    latency_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_research_started ON research_runs(started_utc DESC);
CREATE INDEX IF NOT EXISTS idx_research_event ON research_runs(event_id);

CREATE TABLE IF NOT EXISTS tool_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    research_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    tool_name TEXT NOT NULL,
    args_json TEXT NOT NULL,
    why TEXT NOT NULL DEFAULT '',
    called_utc TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    result_summary TEXT NOT NULL,
    result_snapshot_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tool_calls_research ON tool_calls(research_id, step);

CREATE TABLE IF NOT EXISTS risk_checks (
    risk_id TEXT PRIMARY KEY,
    research_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    intent_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    action TEXT NOT NULL,
    execution_policy TEXT NOT NULL,
    checked_utc TEXT NOT NULL,
    approved INTEGER NOT NULL,
    decision_status TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    planned_qty INTEGER NOT NULL DEFAULT 0,
    ref_price TEXT,
    limit_price TEXT,
    reserved_notional TEXT NOT NULL DEFAULT '0',
    reserved_sell_qty INTEGER NOT NULL DEFAULT 0,
    quote_snapshot_json TEXT,
    account_snapshot_json TEXT,
    expires_utc TEXT
);

CREATE INDEX IF NOT EXISTS idx_risk_research ON risk_checks(research_id);

CREATE TABLE IF NOT EXISTS orders (
    order_ref TEXT PRIMARY KEY,
    intent_key TEXT NOT NULL UNIQUE,
    risk_id TEXT NOT NULL,
    research_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    account_masked TEXT NOT NULL,
    port INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    action TEXT NOT NULL,
    order_type TEXT NOT NULL,
    tif TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    decision_ref_price TEXT,
    limit_price TEXT,
    reserved_notional TEXT NOT NULL DEFAULT '0',
    broker_order_id INTEGER,
    status TEXT NOT NULL,
    filled_qty INTEGER NOT NULL DEFAULT 0,
    remaining_qty INTEGER NOT NULL,
    avg_fill_price TEXT,
    created_utc TEXT NOT NULL,
    sent_utc TEXT,
    broker_ack_utc TEXT,
    first_fill_utc TEXT,
    completed_utc TEXT,
    cancel_after_utc TEXT,
    target_session_date TEXT,
    messages_json TEXT NOT NULL DEFAULT '[]',
    is_replay INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status, symbol);
CREATE INDEX IF NOT EXISTS idx_orders_research ON orders(research_id);

CREATE TABLE IF NOT EXISTS order_fills (
    fill_id TEXT PRIMARY KEY,
    order_ref TEXT NOT NULL,
    research_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    action TEXT NOT NULL,
    filled_qty INTEGER NOT NULL,
    fill_price TEXT NOT NULL,
    fill_utc TEXT NOT NULL,
    cumulative_qty INTEGER NOT NULL,
    remaining_qty INTEGER NOT NULL,
    commission TEXT,
    exchange TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_fills_symbol ON order_fills(symbol, fill_utc);
CREATE INDEX IF NOT EXISTS idx_fills_order ON order_fills(order_ref);

CREATE TABLE IF NOT EXISTS holdings_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_utc TEXT NOT NULL,
    source TEXT NOT NULL,
    account_masked TEXT NOT NULL,
    port INTEGER NOT NULL,
    readonly_only INTEGER NOT NULL DEFAULT 0,
    connection_status TEXT NOT NULL,
    connection_note TEXT NOT NULL DEFAULT '',
    values_json TEXT NOT NULL,
    positions_json TEXT NOT NULL,
    open_orders_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kline_alerts (
    alert_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    bar_date TEXT NOT NULL,
    detected_utc TEXT NOT NULL,
    code TEXT NOT NULL,
    bias TEXT NOT NULL,
    detail TEXT NOT NULL,
    close_price TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_kline_symbol ON kline_alerts(symbol, bar_date);

CREATE TABLE IF NOT EXISTS intraday_bars (
    symbol TEXT NOT NULL,
    bar_utc TEXT NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume TEXT NOT NULL,
    source TEXT NOT NULL,
    delayed INTEGER NOT NULL DEFAULT 0,
    updated_utc TEXT NOT NULL,
    PRIMARY KEY (symbol, bar_utc)
);

CREATE TABLE IF NOT EXISTS market_data_status (
    symbol TEXT PRIMARY KEY,
    timeframe TEXT NOT NULL,
    available INTEGER NOT NULL,
    delayed INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    updated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_pnl (
    trade_date TEXT PRIMARY KEY,
    account_masked TEXT NOT NULL,
    base_currency TEXT NOT NULL DEFAULT 'USD',
    nlv_usd TEXT NOT NULL,
    cash_usd TEXT NOT NULL,
    positions_value_usd TEXT NOT NULL,
    prev_nlv_usd TEXT,
    daily_pnl_usd TEXT NOT NULL,
    daily_pnl_pct TEXT NOT NULL,
    cum_pnl_usd TEXT NOT NULL,
    cum_pnl_pct TEXT NOT NULL,
    realized_pnl_usd TEXT,
    unrealized_pnl_usd TEXT,
    fills_count INTEGER NOT NULL DEFAULT 0,
    native_nlv TEXT,
    fx_base_per_usd TEXT,
    updated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS macro_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    taken_utc TEXT NOT NULL,
    source TEXT NOT NULL,
    regime TEXT NOT NULL,
    vix TEXT,
    tnx_yield TEXT,
    dxy TEXT,
    wti_crude TEXT,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_macro_taken ON macro_snapshots(taken_utc DESC);

CREATE TABLE IF NOT EXISTS mtf_bars (
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    bar_utc TEXT NOT NULL,
    open TEXT NOT NULL,
    high TEXT NOT NULL,
    low TEXT NOT NULL,
    close TEXT NOT NULL,
    volume TEXT NOT NULL,
    source TEXT NOT NULL,
    delayed INTEGER NOT NULL DEFAULT 0,
    updated_utc TEXT NOT NULL,
    PRIMARY KEY (symbol, timeframe, bar_utc)
);

CREATE INDEX IF NOT EXISTS idx_mtf_bars_sym_tf ON mtf_bars(symbol, timeframe, bar_utc);

CREATE TABLE IF NOT EXISTS position_watermarks (
    symbol TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    high_price TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    PRIMARY KEY (symbol, entry_key)
);

CREATE TABLE IF NOT EXISTS kline_watches (
    watch_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    condition TEXT NOT NULL,
    target_price TEXT,
    target_pct TEXT,
    min_vol_ratio TEXT NOT NULL DEFAULT '0',
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    source_research_id TEXT,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    expires_utc TEXT NOT NULL,
    triggered_utc TEXT,
    trigger_price TEXT,
    trigger_event_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_kline_watches_status ON kline_watches(status, symbol);

CREATE TABLE IF NOT EXISTS desk_heartbeat (
    name TEXT PRIMARY KEY,
    last_connected_poll_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS downtime_outages (
    outage_id TEXT PRIMARY KEY,
    gap_start_utc TEXT NOT NULL,
    gap_end_utc TEXT NOT NULL,
    detected_utc TEXT NOT NULL,
    basis TEXT,
    status TEXT NOT NULL,
    note TEXT,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS downtime_exits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    outage_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    entry_order_ref TEXT,
    quantity TEXT,
    avg_cost TEXT,
    reason_code TEXT NOT NULL,
    ny_date TEXT NOT NULL,
    trigger_utc TEXT,
    trigger_detail TEXT,
    research_id TEXT,
    decision TEXT,
    status TEXT NOT NULL,
    fill_utc TEXT,
    fill_price TEXT,
    fill_basis TEXT,
    bars_source TEXT,
    prompt_version TEXT,
    model TEXT,
    close_order_ref TEXT,
    close_status TEXT,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    UNIQUE(outage_id, symbol, reason_code, ny_date)
);
"""

# research_runs.trigger_source of the downtime backfill's simulated runs: live past-decision reads and the stale-run
# recovery skip them (a backfill run is started at a past as-of time, so its started_utc always looks stale).
BACKFILL_TRIGGER_SOURCE = "downtime_backfill"
# Shown on every view of a backfill run outside 交易紀錄 (ruling R30 I3); the same text as trades.BACKFILL_LABEL.
BACKFILL_MARKER_LABEL = "系統關閉 · AI 模擬補登"


# desk_control keys (schema v2)
RECONCILIATION_LOCK_KEY = "RECONCILIATION_REQUIRED"
EXECUTION_COVERAGE_KEY = "EXECUTION_COVERAGE"
RECONCILE_RESULTS = ("OK", "MISMATCH", "INCOMPLETE")

_RECONCILE_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS reconcile_runs (
    run_id TEXT PRIMARY KEY,
    started_utc TEXT NOT NULL,
    completed_utc TEXT,
    lease_generation INTEGER,
    open_orders_ok INTEGER NOT NULL DEFAULT 0,
    executions_ok INTEGER NOT NULL DEFAULT 0,
    positions_ok INTEGER NOT NULL DEFAULT 0,
    execution_watermark_utc TEXT,
    result TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}'
)
"""

# schema v3 (Phase 3): position epochs and exit incidents (additive tables only)
EXIT_MONITOR_HEALTH_KEY = "EXIT_MONITOR_HEALTH"
_EPOCH_SELECT_SQL = "SELECT symbol, n, epoch_id, opened_utc, closed_utc, source FROM position_epochs"
_EPOCH_INSERT_OPEN_SQL = (
    "INSERT OR IGNORE INTO position_epochs (symbol, n, epoch_id, opened_utc, closed_utc, source) VALUES (?, ?, ?, ?, NULL, ?)"
)
_EPOCH_CLOSE_SQL = "UPDATE position_epochs SET closed_utc = ? WHERE epoch_id = ? AND closed_utc IS NULL"
_POSITION_EPOCHS_DDL = """
CREATE TABLE IF NOT EXISTS position_epochs (
    symbol TEXT NOT NULL,
    n INTEGER NOT NULL,
    epoch_id TEXT NOT NULL UNIQUE,
    opened_utc TEXT NOT NULL,
    closed_utc TEXT,
    source TEXT NOT NULL,
    PRIMARY KEY (symbol, n)
)
"""
_EXIT_INCIDENTS_DDL = """
CREATE TABLE IF NOT EXISTS position_exit_incidents (
    incident_id TEXT PRIMARY KEY,
    symbol TEXT NOT NULL,
    epoch_id TEXT,
    state TEXT NOT NULL,
    reasons_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    holds INTEGER NOT NULL DEFAULT 0,
    drive_seq INTEGER NOT NULL DEFAULT 0,
    drives_json TEXT NOT NULL DEFAULT '{}',
    last_drive_utc TEXT,
    next_review_utc TEXT,
    opened_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    escalated_utc TEXT,
    resolved_utc TEXT,
    resolution TEXT,
    last_event_id TEXT,
    last_order_ref TEXT,
    last_note TEXT
)
"""

# Schema v4 (user decision 2026-12-18): a plan update of a held position, accepted from an AI HOLD on an EOD_EXIT /
# TIME_STOP review (event_desk/plan_update.py). Additive; the migration creates no row.
_PLAN_UPDATES_DDL = """
CREATE TABLE IF NOT EXISTS position_plan_updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    entry_key TEXT NOT NULL,
    epoch_id TEXT,
    research_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    anchor_ny_date TEXT NOT NULL,
    holding_days INTEGER,
    stop_pct TEXT,
    prev_holding_days INTEGER,
    prev_stop_pct TEXT,
    created_utc TEXT NOT NULL,
    UNIQUE (research_id, symbol)
)
"""


def snapshot_taken_if_fresh(snap: dict | None, now_utc: dt.datetime, max_age_seconds: float) -> dt.datetime | None:
    """taken_utc of a CONNECTED ibkr_paper holdings snapshot no older than max_age_seconds, else None (fail closed)."""
    if not isinstance(snap, dict) or snap.get("source") != "ibkr_paper" or str(snap.get("connection_status") or "") != "CONNECTED":
        return None
    try:
        taken = settings.parse_utc(snap["taken_utc"])
    except (KeyError, TypeError, ValueError):
        return None
    age = (now_utc - taken).total_seconds()
    return taken if 0 <= age <= float(max_age_seconds) else None


def snapshot_stk_quantities(snap: dict | None) -> dict[str, object] | None:
    """Symbol -> summed broker STK quantity (Decimal) of a snapshot (unfiltered). A symbol with an unreadable quantity
    maps to the raw value, so positions.reconcile_epochs_with_snapshot leaves it alone. None when positions is unusable."""
    if not isinstance(snap, dict):
        return None
    raw = snap.get("positions")
    if raw is None:
        raw = []
    if not isinstance(raw, list):
        return None
    out: dict[str, object] = {}
    for p in raw:
        if not isinstance(p, dict) or p.get("sec_type") not in (None, "", "STK"):
            continue
        sym = str(p.get("symbol") or "").upper()
        if not sym:
            continue
        q = commission_mod.to_decimal(p.get("quantity"))
        prev = out.get(sym, Decimal(0))
        if q is None or not isinstance(prev, Decimal):
            out[sym] = str(p.get("quantity"))
            continue
        out[sym] = prev + q
    return out


# Corroboration of "flat" (Phase 3 review): ib_async's connect() only logs a timed-out position sync and returns, so a
# CONNECTED snapshot may list no positions or only some. A runtime incident resolution by POSITION_CLOSED and a runtime
# epoch close therefore need either two snapshots in a row that both show the symbol flat, or one fresh flat snapshot
# plus counted desk fills of a desk_fills epoch that net to <= 0 with at least one SELL. Each snapshot comes from its own
# connect / disconnect (ibkr.PaperExecutor._fetch_snapshot_unlocked), so two in a row are two separate position syncs.
FLAT_TWO_SNAPSHOTS = "TWO_SNAPSHOTS"
FLAT_SNAPSHOT_AND_FILLS = "SNAPSHOT_AND_FILLS"


def snapshot_shows_flat(snap: dict | None, symbol: str) -> bool:
    """True when a snapshot's positions list is usable and shows `symbol` at STK quantity <= 0 (absent counts as 0)."""
    qty = snapshot_stk_quantities(snap)
    if qty is None:
        return False
    q = qty.get(symbol.upper(), Decimal(0))
    return isinstance(q, Decimal) and q <= 0


def _parse_utc_or_none(raw: object) -> dt.datetime | None:
    try:
        return settings.parse_utc(raw) if raw else None
    except (TypeError, ValueError):
        return None


def epoch_fills_net_flat(fills: list[dict], symbol: str, epoch: dict | None) -> bool:
    """True when the epoch was opened by counted desk fills (source desk_fills) and the counted desk fills of `symbol`
    inside its window (opened_utc .. closed_utc, open-ended while the epoch is open) include at least one SELL and net to
    <= 0. An epoch opened from a snapshot (a manual position, or a desk BUY whose fill was recorded after the snapshot
    showed it, so the BUY lies before opened_utc) never qualifies: its window need not hold the BUY, and a partial SELL
    alone would "net" below zero. Such an epoch, or one without a desk SELL, closes only by two flat snapshots."""
    if not isinstance(epoch, dict) or epoch.get("source") != positions.SOURCE_DESK_FILLS:
        return False
    opened = _parse_utc_or_none(epoch.get("opened_utc"))
    closed = _parse_utc_or_none(epoch.get("closed_utc")) if epoch.get("closed_utc") else None
    if opened is None:
        return False
    sym = symbol.upper()
    net = Decimal(0)
    sold = False
    for f in fills:
        if str(f.get("symbol") or "").upper() != sym:
            continue
        ts = _parse_utc_or_none(f.get("fill_utc"))
        q = commission_mod.to_decimal(f.get("filled_qty"))
        if ts is None or q is None or ts < opened or (closed is not None and ts > closed):
            continue
        action = str(f.get("action") or "")
        if action == "BUY":
            net += q
        elif action == "SELL":
            net -= q
            sold = True
    return sold and net <= 0


class _LazyDecisions(Mapping):
    """research_id -> the run's decisions, read through DeskStore.get_research_detail on first use (cached)."""

    def __init__(self, store: DeskStore):
        self._store = store
        self._cache: dict[str, list] = {}

    def __getitem__(self, research_id: str) -> list:
        rid = str(research_id or "")
        if not rid:
            return []
        if rid not in self._cache:
            detail = self._store.get_research_detail(rid)
            self._cache[rid] = list((detail or {}).get("decisions") or [])
        return self._cache[rid]

    def __iter__(self):
        return iter(self._cache)

    def __len__(self) -> int:
        return len(self._cache)


def _rollback_on_error(fn):
    """Run a BEGIN IMMEDIATE ... COMMIT method under the store lock; on ANY exception roll back an open transaction
    (so the shared connection is never left inside a transaction) and re-raise the original exception."""

    @functools.wraps(fn)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            try:
                return fn(self, *args, **kwargs)
            except BaseException:
                if self._conn.in_transaction:
                    try:
                        self._conn.execute("ROLLBACK")
                    except sqlite3.Error:
                        logger.exception("ROLLBACK failed after an error in %s", fn.__name__)
                raise

    return wrapper


def _jdump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str)


def _jload(raw: str | None, default=None):
    if not raw:
        return default
    return json.loads(raw)


def _iso(val: dt.datetime | str | None) -> str | None:
    if val is None:
        return None
    if isinstance(val, str):
        return val
    if val.tzinfo is None:
        val = val.replace(tzinfo=dt.timezone.utc)
    return val.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class DeskStore:
    def __init__(self, db_path: Path = settings.DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self.pre_migration_backup: Path | None = None
        self.exec_id_repair: dict = {"repaired": 0, "collisions": 0}
        self.exec_id_superseded: dict = {"superseded": 0, "order_refs": []}
        self._conn.executescript(_SCHEMA)
        sqlite_guard.apply_durability(self._conn, synchronous="FULL")
        self.sqlite_runtime = sqlite_guard.check_runtime(self._conn)
        if self.sqlite_runtime.wal_fix != "FIXED":
            logger.warning("%s", self.sqlite_runtime.message)
        self._migrate_schema()

    def _migrate_schema(self) -> None:
        """Apply ordered schema migrations tracked by PRAGMA user_version (fail closed on newer versions)."""
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            uv = int(self._conn.execute("PRAGMA user_version").fetchone()[0])
            if uv > SCHEMA_VERSION:
                raise RuntimeError(
                    f"database schema user_version {uv} is newer than supported {SCHEMA_VERSION}"
                )
            if uv < SCHEMA_VERSION and self._has_rows():
                self._backup_before_migration(uv)  # fail closed: no migration step without a verified copy
            elif uv == SCHEMA_VERSION and (self._exec_id_repair_plan()[0] or self._supersede_plan()):
                # a database migrated by the first v2 step (fills stored before v2 left without broker_exec_id, or a
                # correction pair stored before v2 left with both revisions counted): the repair below writes, so it
                # gets the same verified copy first
                self._backup_before_migration(uv, label="exec-id-repair")
            # Legacy v0 additive columns kept idempotent for older databases
            self._add_missing_columns("events", (("error", "TEXT"),))
            # last mark the exit monitor priced each position at (live bid in RTH, else daily close): for the holdings table
            self._add_missing_text_columns("position_watermarks", ("last_mark_price", "last_mark_source", "last_mark_utc"))
            # downtime outages (ruling R30 I2): the reconnect snapshot time survives run_backfill's note rewrites, and the
            # worker's automatic retries of a FAILED / PARTIAL outage are counted
            self._add_missing_text_columns("downtime_outages", ("after_from_utc", "retry_count", "last_retry_utc"))

            # v1: worker lease, control state, trade authorizations, source/auth/epoch/snapshot/quote binding
            lease.ensure_schema(self._conn)
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS desk_control (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_utc TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS trade_authorizations (
                    auth_id TEXT PRIMARY KEY,
                    order_ref TEXT NOT NULL UNIQUE,
                    intent_key TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    action TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    order_type TEXT NOT NULL,
                    tif TEXT NOT NULL,
                    limit_price TEXT,
                    source_mode TEXT NOT NULL,
                    config_hash TEXT NOT NULL,
                    position_epoch TEXT,
                    snapshot_id TEXT NOT NULL,
                    quote_id TEXT,
                    risk_check_id TEXT NOT NULL,
                    issued_utc TEXT NOT NULL,
                    expires_utc TEXT NOT NULL
                )
                """
            )
            self._add_missing_columns(
                "orders",
                (
                    ("source_mode", "TEXT"),
                    ("auth_id", "TEXT"),
                    ("position_epoch", "TEXT"),
                    ("snapshot_id", "TEXT"),
                    ("quote_id", "TEXT"),
                    ("config_hash", "TEXT"),
                ),
            )
            self._add_missing_columns(
                "events",
                (
                    ("claimed_by", "TEXT"),
                    ("lease_generation", "INTEGER"),
                ),
            )
            self._add_missing_columns(
                "downtime_exits",
                (
                    ("decision_utc", "TEXT"),
                    ("source_mode", "TEXT"),
                ),
            )
            if uv < 1:
                self._conn.execute("UPDATE downtime_exits SET source_mode = 'backfill' WHERE source_mode IS NULL")
                self._conn.execute(
                    "UPDATE orders SET source_mode = CASE WHEN is_replay = 1 THEN 'replay' ELSE 'live' END WHERE source_mode IS NULL"
                )
                self._conn.execute("PRAGMA user_version = 1")

            # v2: execution revisions, commission status, cancel-in-flight times, reconcile runs (additive only)
            self._add_missing_columns(
                "order_fills",
                (
                    ("broker_exec_id", "TEXT"),
                    ("exec_revision", "INTEGER NOT NULL DEFAULT 0"),
                    ("superseded", "INTEGER NOT NULL DEFAULT 0"),
                    ("commission_status", "TEXT"),
                ),
            )
            self._add_missing_columns(
                "orders",
                (
                    ("cancel_requested_utc", "TEXT"),
                    ("terminal_confirmed_utc", "TEXT"),
                    ("cancel_reason", "TEXT"),
                ),
            )
            self._conn.execute(_RECONCILE_RUNS_DDL)
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_reconcile_runs_started ON reconcile_runs(started_utc)")
            self._conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_fills_exec_rev ON order_fills(broker_exec_id, exec_revision)"
                " WHERE broker_exec_id IS NOT NULL"
            )
            if uv < 2:
                # commission_status of rows from before v2 is derived (REPORTED only for a stored non-zero commission);
                # the stored commission value itself is never touched
                for fr in self._conn.execute("SELECT fill_id, commission FROM order_fills WHERE commission_status IS NULL").fetchall():
                    status, _ = commission_mod.classify_stored({"commission": fr["commission"]})
                    self._conn.execute(
                        "UPDATE order_fills SET commission_status = ? WHERE fill_id = ? AND commission_status IS NULL",
                        (status, fr["fill_id"]),
                    )
                self._conn.execute("PRAGMA user_version = 2")
            self._repair_legacy_exec_ids()

            # v3: position epochs and exit incidents (additive); epochs backfilled from counted fills, no incident created
            self._ensure_v3_schema()
            if uv < 3:
                self._backfill_epochs_from_fills()
                self._conn.execute("PRAGMA user_version = 3")

            # v4: plan updates of held positions from an AI HOLD on a time exit (additive; no row is created here)
            self._conn.execute(_PLAN_UPDATES_DDL)
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_plan_updates_entry ON position_plan_updates(symbol, entry_key, id)")
            if uv < 4:
                self._conn.execute("PRAGMA user_version = 4")

            # v5: the BUY caps record per risk check / order (Phase 4 wave 2; additive, no row is created here)
            self._conn.execute(buy_caps_wiring.BUY_CAP_RECORDS_DDL)
            self._conn.execute(buy_caps_wiring.BUY_CAP_RECORDS_INDEX)
            if uv < 5:
                self._conn.execute("PRAGMA user_version = 5")
            self._conn.execute("COMMIT")
        except Exception:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    def _has_rows(self) -> bool:
        """True when any user table of this database holds at least one row."""
        names = [
            r["name"]
            for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
        ]
        for name in names:
            quoted = '"' + str(name).replace('"', '""') + '"'
            if self._conn.execute(f"SELECT 1 FROM {quoted} LIMIT 1").fetchone() is not None:
                return True
        return False

    def _exec_id_repair_plan(self) -> tuple[list[tuple[str, int, int]], int]:
        """([(base, revision, rowid)], collisions) for order_fills rows without broker_exec_id whose fill_id has the
        known IB execution id shape (order_state.parse_exec_id, the split the reconcile uses). A (base, revision) that
        another row already holds, or that an earlier legacy row (lower rowid) takes, is a collision: that row is left
        as it is (NULL) and only counted. No table / column yet (a database before v2): nothing to plan."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(order_fills)")}
        if not {"broker_exec_id", "exec_revision"} <= cols:
            return [], 0
        taken = {
            (r["broker_exec_id"], int(r["exec_revision"] or 0))
            for r in self._conn.execute("SELECT broker_exec_id, exec_revision FROM order_fills WHERE broker_exec_id IS NOT NULL")
        }
        plan: list[tuple[str, int, int]] = []
        collisions = 0
        for r in self._conn.execute("SELECT rowid AS rid, fill_id FROM order_fills WHERE broker_exec_id IS NULL ORDER BY rowid").fetchall():
            parsed = order_state.parse_exec_id(r["fill_id"])
            if parsed is None:
                continue
            if parsed in taken:
                collisions += 1
                continue
            taken.add(parsed)
            plan.append((parsed[0], parsed[1], int(r["rid"])))
        return plan, collisions

    def _repair_legacy_exec_ids(self) -> None:
        """Fill broker_exec_id / exec_revision of fills stored before v2 (their fill_id is the full IB execution id), so
        a later correction of such a fill supersedes it instead of being counted as a new execution. Idempotent: only
        NULL broker_exec_id rows are touched, fill_id and every other value are left as they are, and a collision on
        (base, revision) leaves the later row NULL (counted in the log) instead of failing on the unique index."""
        plan, collisions = self._exec_id_repair_plan()
        for base, rev, rid in plan:
            self._conn.execute(
                "UPDATE order_fills SET broker_exec_id = ?, exec_revision = ? WHERE rowid = ? AND broker_exec_id IS NULL", (base, rev, rid)
            )
        if plan or collisions:
            logger.warning(
                "schema v2 execution id repair: %d legacy fill(s) given broker_exec_id / exec_revision; %d left NULL (collision)",
                len(plan),
                collisions,
            )
        self.exec_id_repair = {"repaired": len(plan), "collisions": collisions}
        self._supersede_legacy_revisions()

    def _supersede_plan(self) -> list[tuple[int, str]]:
        """[(rowid, order_ref)] of order_fills rows not yet marked superseded although the same order holds a higher
        revision of the same broker_exec_id (the rule record_fill_ex applies on insert). Only a correction pair stored
        before v2 can be in this state. No column yet (a database before v2): nothing to plan."""
        cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(order_fills)")}
        if not {"broker_exec_id", "exec_revision", "superseded"} <= cols:
            return []
        rows = self._conn.execute(
            "SELECT f.rowid AS rid, f.order_ref FROM order_fills f WHERE f.broker_exec_id IS NOT NULL AND f.superseded = 0"
            " AND EXISTS (SELECT 1 FROM order_fills g WHERE g.broker_exec_id = f.broker_exec_id AND g.order_ref = f.order_ref"
            " AND g.exec_revision > f.exec_revision) ORDER BY f.rowid"
        ).fetchall()
        return [(int(r["rid"]), str(r["order_ref"])) for r in rows]

    def _supersede_legacy_revisions(self) -> None:
        """Mark every lower revision of a (order_ref, broker_exec_id) group superseded, keeping only the highest one
        counted, for correction pairs stored before v2. `superseded` is a v2 column, so no pre-existing value is
        rewritten; idempotent (only rows still at superseded = 0 are touched). orders.filled_qty / avg_fill_price of
        the affected orders are NOT recomputed: old code summed both revisions into them, so they are named in a
        warning and the reconcile position check is what flags any difference."""
        plan = self._supersede_plan()
        for rid, _ref in plan:
            self._conn.execute("UPDATE order_fills SET superseded = 1 WHERE rowid = ? AND superseded = 0", (rid,))
        refs = sorted({ref for _rid, ref in plan})
        if plan:
            logger.warning(
                "schema v2 revision repair: %d lower execution revision(s) stored before v2 marked superseded; stored order "
                "totals (filled_qty, avg_fill_price) of %s were computed from both revisions and are left as stored",
                len(plan),
                ", ".join(refs),
            )
        self.exec_id_superseded = {"superseded": len(plan), "order_refs": refs}

    def _backup_before_migration(self, from_version: int, label: str | None = None) -> None:
        """Online backup (event_desk/backup.py) into backups/ next to the database, before any migration step. Each
        attempt gets its own sub-folder so two processes opening the same database never collide on the file name.
        Any failure refuses the open (fail closed)."""
        tag = label or f"v{from_version}-to-v{SCHEMA_VERSION}"
        dest = self.db_path.parent / "backups" / f"pre-migration-{tag}-{uuid.uuid4().hex[:8]}"
        try:
            res = backup.online_backup(self.db_path, dest, now_utc=settings.utcnow())
        except Exception as exc:
            raise RuntimeError(f"pre-migration backup failed; database not migrated and not opened ({exc})") from exc
        if not res.integrity_ok:
            raise RuntimeError("pre-migration backup failed its integrity check; database not migrated and not opened")
        self.pre_migration_backup = res.path
        logger.warning("schema migration v%s -> v%s: backup written to %s", from_version, SCHEMA_VERSION, res.path)

    def _add_missing_columns(self, table: str, cols: tuple[tuple[str, str], ...]) -> None:
        have = {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
        for col, col_type in cols:
            if col in have:
                continue
            try:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

    def _add_missing_text_columns(self, table: str, cols: tuple[str, ...], known: set[str] | None = None) -> None:
        """Add nullable TEXT columns. The API and the worker open the DB at the same time after a restart, so a column
        the other process added first is not an error."""
        have = known if known is not None else {r["name"] for r in self._conn.execute(f"PRAGMA table_info({table})")}
        for col in cols:
            if col in have:
                continue
            try:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

    # ------------------------------------------------------------------ worker lease & control

    def acquire_worker_lease(
        self,
        *,
        worker_instance_id: str,
        ttl_seconds: float,
        now_utc: dt.datetime,
        pid: int | None = None,
        host: str | None = None,
        name: str = lease.DEFAULT_NAME,
    ) -> lease.Lease:
        with self._lock:
            return lease.acquire(
                self._conn,
                name=name,
                worker_instance_id=worker_instance_id,
                ttl_seconds=ttl_seconds,
                now_utc=now_utc,
                pid=pid,
                host=host,
            )

    def renew_worker_lease(self, current_lease: lease.Lease, *, ttl_seconds: float, now_utc: dt.datetime) -> lease.Lease:
        with self._lock:
            return lease.renew(self._conn, current_lease, ttl_seconds=ttl_seconds, now_utc=now_utc)

    def assert_worker_lease(self, current_lease: lease.Lease, *, now_utc: dt.datetime) -> None:
        with self._lock:
            lease.assert_held(self._conn, current_lease, now_utc=now_utc)

    def release_worker_lease(self, current_lease: lease.Lease, *, now_utc: dt.datetime) -> bool:
        with self._lock:
            return lease.release(self._conn, current_lease, now_utc=now_utc)

    def current_worker_lease(self, name: str = lease.DEFAULT_NAME) -> dict | None:
        with self._lock:
            return lease.current(self._conn, name=name)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> DeskStore:
        return self

    def __exit__(self, *args) -> None:
        self.close()

    # ------------------------------------------------------------------ news & events

    def ingest_news_item(
        self,
        item: dict,
        mapped_etfs: list[str],
        match_reasons: list[str],
        now_utc: dt.datetime,
        market_session: str,
        replay_mode: bool = False,
        max_trigger_age_hours: float | None = None,
        skip_trigger: bool = False,
    ) -> tuple[bool, str | None]:
        now_s = _iso(now_utc) or ""
        recv_s = _iso(item.get("received_utc") or item.get("fetched_utc")) or now_s
        pub_s = _iso(item.get("published_utc"))
        news_id = str(item["id"])
        is_stale_trigger = False
        if pub_s and max_trigger_age_hours is not None and max_trigger_age_hours > 0:
            try:
                age_h = (now_utc - settings.parse_utc(pub_s)).total_seconds() / 3600.0
                if age_h > float(max_trigger_age_hours):
                    is_stale_trigger = True
            except Exception:
                is_stale_trigger = False
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO news_items (
                        news_id, source, transport, published_utc, received_utc,
                        title, summary, url, raw_tickers_json, mapped_etfs_json, match_reasons_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        news_id,
                        str(item.get("source") or ""),
                        str(item.get("transport") or "poll"),
                        pub_s,
                        recv_s,
                        str(item.get("title") or ""),
                        str(item.get("summary") or ""),
                        str(item.get("url") or ""),
                        _jdump(item.get("tickers") or []),
                        _jdump(mapped_etfs),
                        _jdump(match_reasons),
                    ),
                )
                news_inserted = cur.rowcount == 1
                event_id: str | None = None
                if mapped_etfs and not is_stale_trigger and not skip_trigger:
                    dedupe = f"news:{news_id}"
                    existing = self._conn.execute(
                        "SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)
                    ).fetchone()
                    if existing:
                        event_id = existing["event_id"]
                    else:
                        event_id = f"ev_news_{news_id}"
                        payload = {
                            "news_id": news_id,
                            "source": item.get("source"),
                            "transport": item.get("transport") or "poll",
                            "published_utc": pub_s,
                            "received_utc": recv_s,
                            "title": item.get("title"),
                            "summary": item.get("summary"),
                            "url": item.get("url"),
                            "raw_tickers": item.get("tickers") or [],
                            "mapped_etfs": mapped_etfs,
                            "match_reasons": match_reasons,
                        }
                        self._conn.execute(
                            """
                            INSERT INTO events (
                                event_id, event_type, source, dedupe_key, published_utc, received_utc,
                                market_session, symbols_json, headline, payload_json, status,
                                deferred_until_utc, replay_mode, created_utc, updated_utc
                            ) VALUES (?, 'NEWS', ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, ?, ?, ?)
                            """,
                            (
                                event_id,
                                str(item.get("source") or ""),
                                dedupe,
                                pub_s,
                                recv_s,
                                market_session,
                                _jdump(mapped_etfs),
                                str(item.get("title") or "")[:300],
                                _jdump(payload),
                                1 if replay_mode else 0,
                                now_s,
                                now_s,
                            ),
                        )
                self._conn.execute("COMMIT")
                return news_inserted, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def ingest_kline_alert_event(
        self,
        symbol: str,
        bar_date: str,
        alerts: list[dict],
        features: dict,
        now_utc: dt.datetime,
        market_session: str,
        replay_mode: bool = False,
    ) -> tuple[bool, str | None]:
        if not alerts:
            return False, None
        now_s = _iso(now_utc) or ""
        codes = sorted(str(a["code"]) for a in alerts)
        sig = hashlib.sha1(",".join(codes).encode("utf-8")).hexdigest()[:8]
        dedupe = f"kline:{symbol}:{bar_date}:{sig}"
        event_id = f"ev_kline_{symbol}_{bar_date}_{sig}"
        payload = {
            "symbol": symbol,
            "bar_date": bar_date,
            "alerts": alerts,
            "features": features,
            "close_price": features.get("close"),
        }
        headline = f"{symbol} {bar_date}: {', '.join(codes)}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)
                ).fetchone()
                if existing:
                    self._conn.execute("COMMIT")
                    return False, existing["event_id"]
                self._conn.execute(
                    """
                    INSERT INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, 'KLINE_ALERT', 'kline', ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, ?, ?, ?)
                    """,
                    (
                        event_id,
                        dedupe,
                        now_s,
                        now_s,
                        market_session,
                        _jdump([symbol]),
                        headline[:300],
                        _jdump(payload),
                        1 if replay_mode else 0,
                        now_s,
                        now_s,
                    ),
                )
                for a in alerts:
                    alert_id = f"al_{symbol}_{bar_date}_{a['code']}"
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO kline_alerts (
                            alert_id, event_id, symbol, bar_date, detected_utc, code, bias, detail, close_price
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            alert_id,
                            event_id,
                            symbol,
                            bar_date,
                            now_s,
                            str(a["code"]),
                            str(a["bias"]),
                            str(a["detail"]),
                            str(features.get("close") or ""),
                        ),
                    )
                self._conn.execute("COMMIT")
                return True, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def enqueue_revalidation_event(
        self,
        parent_event_id: str,
        parent_research_id: str,
        symbols: list[str],
        scheduled_utc: dt.datetime,
        original_payload: dict,
        now_utc: dt.datetime,
        replay_mode: bool = False,
    ) -> tuple[bool, str]:
        sched_s = _iso(scheduled_utc) or ""
        now_s = _iso(now_utc) or ""
        dedupe = f"revalidate:{parent_event_id}:{sched_s[:10]}"
        event_id = f"ev_reval_{hashlib.sha1(dedupe.encode('utf-8')).hexdigest()[:12]}"
        payload = {
            **original_payload,
            "parent_event_id": parent_event_id,
            "parent_research_id": parent_research_id,
            "scheduled_rth_utc": sched_s,
        }
        headline = f"[RTH Re-validate] {original_payload.get('title') or ', '.join(symbols)}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)
                ).fetchone()
                if existing:
                    self._conn.execute("COMMIT")
                    return False, existing["event_id"]
                self._conn.execute(
                    """
                    INSERT INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, 'REVALIDATE_RTH', ?, ?, ?, ?, 'PRE_MARKET', ?, ?, ?, 'DEFERRED_TO_RTH', ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        str(original_payload.get("source") or "revalidation"),
                        dedupe,
                        original_payload.get("published_utc"),
                        original_payload.get("received_utc") or now_s,
                        _jdump(symbols),
                        headline[:300],
                        _jdump(payload),
                        sched_s,
                        1 if replay_mode else 0,
                        now_s,
                        now_s,
                    ),
                )
                self._conn.execute("COMMIT")
                return True, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @staticmethod
    def redo_dedupe_key(research_id: str) -> str:
        return f"redo:{research_id}"

    def find_event_by_dedupe(self, dedupe_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
            return self._row_to_event(row)

    def latest_research_for_event(self, event_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT research_id, status FROM research_runs WHERE event_id = ? ORDER BY started_utc DESC LIMIT 1",
                (event_id,),
            ).fetchone()
            return dict(row) if row else None

    def enqueue_redo_event(
        self,
        *,
        original_event: dict,
        research_id: str,
        blocked_reason: str,
        now_utc: dt.datetime,
        market_session: str,
    ) -> tuple[bool, str]:
        """Queue a fresh PENDING copy of `original_event` so the worker re-runs the whole research and risk gate.

        Same event_type and source (model routing and the risk policy key on them). payload.parent_event_id keeps the
        original root event, so risk.py builds the same intent_key and the UNIQUE orders.intent_key stops a second
        order for the same trigger, however many redos are made. One redo per research (dedupe redo:{research_id})."""
        dedupe = self.redo_dedupe_key(research_id)
        event_id = f"ev_redo_{hashlib.sha1(dedupe.encode('utf-8')).hexdigest()[:12]}"
        now_s = _iso(now_utc) or ""
        orig_payload = dict(original_event.get("payload") or {})
        root_event_id = str(orig_payload.get("parent_event_id") or original_event["event_id"])
        orig_received = original_event.get("received_utc")
        payload = {
            **orig_payload,
            "parent_event_id": root_event_id,
            "parent_research_id": research_id,
            "redo_of_event_id": original_event["event_id"],
            "redo_of_research_id": research_id,
            "redo_requested_utc": now_s,
            "original_received_utc": orig_payload.get("original_received_utc") or orig_received,
            "redo_note": (
                f"MANUAL REDO requested by the user at {now_s}. The original trigger was received at "
                f"{orig_payload.get('original_received_utc') or orig_received} "
                f"and researched in {research_id}, but it was blocked by a system error: {blocked_reason[:200]}. "
                "Prices have moved since the original trigger: re-check the setup with live tools before any trade, "
                "and return HOLD if it no longer holds."
            ),
        }
        headline = f"[REDO] {original_event.get('headline') or ''}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute("SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)).fetchone()
                if existing:
                    self._conn.execute("COMMIT")
                    return False, existing["event_id"]
                self._conn.execute(
                    """
                    INSERT INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, 0, ?, ?)
                    """,
                    (
                        event_id,
                        str(original_event["event_type"]),
                        str(original_event["source"]),
                        dedupe,
                        original_event.get("published_utc"),
                        now_s,
                        market_session,
                        _jdump(original_event.get("symbols") or []),
                        headline[:300],
                        _jdump(payload),
                        now_s,
                        now_s,
                    ),
                )
                self._conn.execute("COMMIT")
                return True, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def ingest_exit_event(
        self,
        *,
        symbol: str,
        reason_code: str,
        detail: str,
        payload: dict,
        now_utc: dt.datetime,
        market_session: str,
        replay_mode: bool = False,
    ) -> tuple[bool, str | None]:
        """Enqueue an idempotent daily POSITION_EXIT event (STOP_LOSS / TIME_STOP)."""
        sym = symbol.upper()
        ny_date = now_utc.astimezone(settings.NY).date().isoformat()
        now_s = _iso(now_utc) or ""
        dedupe = f"exit:{sym}:{reason_code}:{ny_date}"
        event_id = f"ev_exit_{sym}_{reason_code}_{ny_date}"
        headline = f"[風控出場 {reason_code}] {sym}: {detail}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    "SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)
                ).fetchone()
                if existing:
                    self._conn.execute("COMMIT")
                    return False, existing["event_id"]
                self._conn.execute(
                    """
                    INSERT INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, 'POSITION_EXIT', 'exit_monitor', ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, ?, ?, ?)
                    """,
                    (
                        event_id,
                        dedupe,
                        now_s,
                        now_s,
                        market_session,
                        _jdump([sym]),
                        headline[:300],
                        _jdump(payload),
                        1 if replay_mode else 0,
                        now_s,
                        now_s,
                    ),
                )
                self._conn.execute("COMMIT")
                return True, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def ingest_mtf_setup_event(
        self,
        *,
        symbol: str,
        setup_code: str,
        bar_utc: str,
        summary: str,
        payload: dict,
        now_utc: dt.datetime,
        market_session: str,
        cooldown_minutes: int = 60,
        replay_mode: bool = False,
    ) -> tuple[bool, str | None]:
        """Enqueue an MTF_SETUP event with per-symbol/setup cooldown deduplication."""
        sym = symbol.upper()
        now_s = _iso(now_utc) or ""
        cutoff_s = _iso(now_utc - dt.timedelta(minutes=max(1, int(cooldown_minutes)))) or ""
        dedupe = f"mtf:{sym}:{setup_code}:{bar_utc}"
        event_id = new_id("ev_mtf")
        headline = f"[多週期共振 {setup_code}] {sym}: {summary}"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                exact = self._conn.execute(
                    "SELECT event_id FROM events WHERE dedupe_key = ?", (dedupe,)
                ).fetchone()
                if exact:
                    self._conn.execute("COMMIT")
                    return False, exact["event_id"]
                recent = self._conn.execute(
                    """
                    SELECT event_id, symbols_json, payload_json FROM events
                    WHERE event_type = 'MTF_SETUP' AND received_utc >= ?
                    ORDER BY received_utc DESC
                    """,
                    (cutoff_s,),
                ).fetchall()
                for row in recent:
                    syms = _jload(row["symbols_json"], [])
                    pl = _jload(row["payload_json"], {})
                    if sym in syms and pl.get("setup_code") == setup_code:
                        self._conn.execute("COMMIT")
                        return False, row["event_id"]
                self._conn.execute(
                    """
                    INSERT INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, 'MTF_SETUP', 'mtf_20ma_scanner', ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, ?, ?, ?)
                    """,
                    (
                        event_id,
                        dedupe,
                        bar_utc or now_s,
                        now_s,
                        market_session,
                        _jdump([sym]),
                        headline[:300],
                        _jdump(payload),
                        1 if replay_mode else 0,
                        now_s,
                        now_s,
                    ),
                )
                self._conn.execute("COMMIT")
                return True, event_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @_rollback_on_error
    def save_macro_snapshot(self, snap: dict) -> int:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute(
                """
                INSERT INTO macro_snapshots (
                    taken_utc, source, regime, vix, tnx_yield, dxy, wti_crude, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _iso(snap.get("taken_utc")) or "",
                    str(snap.get("source") or "yfinance"),
                    str(snap.get("regime") or "UNKNOWN"),
                    snap.get("vix"),
                    snap.get("tnx_yield"),
                    snap.get("dxy"),
                    snap.get("wti_crude"),
                    _jdump(snap),
                ),
            )
            self._conn.execute("COMMIT")
            return int(cur.lastrowid)

    def get_macro_snapshot_pit(self, as_of_utc: dt.datetime | None = None) -> dict | None:
        with self._lock:
            if as_of_utc is not None:
                row = self._conn.execute(
                    "SELECT * FROM macro_snapshots WHERE taken_utc <= ? ORDER BY taken_utc DESC, id DESC LIMIT 1",
                    (_iso(as_of_utc),),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM macro_snapshots ORDER BY taken_utc DESC, id DESC LIMIT 1"
                ).fetchone()
        if row is None:
            return None
        return release_guard.scrub(_jload(row["payload_json"], None))

    def _row_to_event(self, row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        d["symbols"] = _jload(d.pop("symbols_json"), [])
        d["payload"] = _jload(d.pop("payload_json"), {})
        d["replay_mode"] = bool(d["replay_mode"])
        return d

    def get_event(self, event_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM events WHERE event_id = ?", (event_id,)).fetchone()
            return self._row_to_event(row)

    def claim_next_pending_event(
        self,
        now_utc: dt.datetime,
        *,
        worker_instance_id: str | None = None,
        lease_generation: int | None = None,
    ) -> dict | None:
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    """
                    SELECT * FROM events
                    WHERE status = 'PENDING'
                       OR (status = 'DEFERRED_TO_RTH' AND deferred_until_utc IS NOT NULL AND deferred_until_utc <= ?)
                    ORDER BY
                        CASE event_type
                            WHEN 'POSITION_EXIT' THEN 0
                            WHEN 'KLINE_WATCH' THEN 1
                            WHEN 'MTF_SETUP' THEN 2
                            WHEN 'SCHEDULED_REVIEW' THEN 3
                            WHEN 'KLINE_ALERT' THEN 4
                            WHEN 'REVALIDATE_RTH' THEN 5
                            WHEN 'NEWS' THEN 6
                            ELSE 7
                        END ASC,
                        received_utc ASC,
                        created_utc ASC
                    LIMIT 1
                    """,
                    (now_s,),
                ).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return None
                self._conn.execute(
                    "UPDATE events SET status = 'PROCESSING', updated_utc = ?, claimed_by = ?, lease_generation = ? WHERE event_id = ?",
                    (now_s, worker_instance_id, lease_generation, row["event_id"]),
                )
                self._conn.execute("COMMIT")
                ev = self._row_to_event(row)
                if ev:
                    ev["status"] = "PROCESSING"
                    ev["claimed_by"] = worker_instance_id
                    ev["lease_generation"] = lease_generation
                return ev
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def expire_stale_pending_news(self, now_utc: dt.datetime, max_age_hours: float = 4.0) -> int:
        """Expire queued non-replay NEWS events older than max_age_hours so fresh/K-line events never starve."""
        if max_age_hours <= 0:
            return 0
        now_s = _iso(now_utc) or ""
        cutoff_s = _iso(now_utc - dt.timedelta(hours=float(max_age_hours))) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                cur = self._conn.execute(
                    """
                    UPDATE events
                    SET status = 'EXPIRED_BACKLOG', updated_utc = ?
                    WHERE status = 'PENDING'
                      AND event_type = 'NEWS'
                      AND replay_mode = 0
                      AND COALESCE(NULLIF(published_utc, ''), received_utc) < ?
                    """,
                    (now_s, cutoff_s),
                )
                self._conn.execute("COMMIT")
                return int(cur.rowcount)
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def pending_old_news(self, now_utc: dt.datetime, max_age_minutes: float) -> list[dict]:
        """PENDING live NEWS events published (or, without a publish time, received) more than max_age_minutes ago.
        A redo the user asked for keeps the original publish time, so it is never listed."""
        cutoff_s = _iso(now_utc - dt.timedelta(minutes=float(max_age_minutes))) or ""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM events
                WHERE status = 'PENDING' AND event_type = 'NEWS' AND replay_mode = 0
                  AND COALESCE(NULLIF(published_utc, ''), received_utc) < ?
                """,
                (cutoff_s,),
            ).fetchall()
        return [ev for ev in (self._row_to_event(r) for r in rows) if ev and not (ev.get("payload") or {}).get("redo_of_event_id")]

    def pending_gate_candidates(self) -> list[dict]:
        """PENDING live events of the types the trigger gate may hold back (trigger_gate.GATED_TYPES)."""
        marks = ",".join("?" for _ in trigger_gate.GATED_TYPES)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM events WHERE status = 'PENDING' AND replay_mode = 0 AND event_type IN ({marks})",
                trigger_gate.GATED_TYPES,
            ).fetchall()
        return [ev for ev in (self._row_to_event(r) for r in rows) if ev]

    @_rollback_on_error
    def gate_events(self, reasons: dict[str, str], now_utc: dt.datetime) -> int:
        """EXPIRED_BACKLOG with error 'gate:<reason>' for events that are still PENDING (a claimed event is left alone)."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            n = 0
            for eid, reason in reasons.items():
                n += self._conn.execute(
                    "UPDATE events SET status = 'EXPIRED_BACKLOG', error = ?, updated_utc = ? WHERE event_id = ? AND status = 'PENDING'",
                    (trigger_gate.ERROR_PREFIX + reason, now_s, eid),
                ).rowcount
            self._conn.execute("COMMIT")
            return n

    def gated_events_since(self, since_utc: dt.datetime) -> list[dict]:
        """Events the trigger gate held back after since_utc, newest first."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM events WHERE status = 'EXPIRED_BACKLOG' AND error LIKE ? AND updated_utc > ?
                ORDER BY received_utc DESC, event_id
                """,
                (trigger_gate.ERROR_PREFIX + "%", _iso(since_utc) or ""),
            ).fetchall()
        return [ev for ev in (self._row_to_event(r) for r in rows) if ev]

    def last_scheduled_review_utc(self) -> dt.datetime | None:
        with self._lock:
            row = self._conn.execute("SELECT MAX(received_utc) AS t FROM events WHERE event_type = 'SCHEDULED_REVIEW'").fetchone()
        return settings.parse_utc(row["t"]) if row and row["t"] else None

    def has_event_key(self, dedupe_key: str) -> bool:
        with self._lock:
            return self._conn.execute("SELECT 1 FROM events WHERE dedupe_key = ?", (dedupe_key,)).fetchone() is not None

    @_rollback_on_error
    def ingest_scheduled_review(
        self, *, dedupe_key: str, symbols: list[str], headline: str, payload: dict, now_utc: dt.datetime, market_session: str
    ) -> str | None:
        """Enqueue one SCHEDULED_REVIEW; None when its slot already has one."""
        now_s = _iso(now_utc) or ""
        event_id = new_id("ev_rev")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO events (
                    event_id, event_type, source, dedupe_key, published_utc, received_utc,
                    market_session, symbols_json, headline, payload_json, status,
                    deferred_until_utc, replay_mode, created_utc, updated_utc
                ) VALUES (?, 'SCHEDULED_REVIEW', 'trigger_policy', ?, NULL, ?, ?, ?, ?, ?, 'PENDING', NULL, 0, ?, ?)
                """,
                (event_id, dedupe_key, now_s, market_session, _jdump(symbols), headline[:300], _jdump(payload), now_s, now_s),
            )
            self._conn.execute("COMMIT")
            return event_id if cur.rowcount == 1 else None

    def expire_old_news(self, event_ids: list[str], now_utc: dt.datetime) -> int:
        """EXPIRED_BACKLOG for the given events that are still PENDING (a claimed event is left alone)."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                n = 0
                for eid in event_ids:
                    n += self._conn.execute(
                        "UPDATE events SET status = 'EXPIRED_BACKLOG', updated_utc = ? WHERE event_id = ? AND status = 'PENDING'",
                        (now_s, eid),
                    ).rowcount
                self._conn.execute("COMMIT")
                return n
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @_rollback_on_error
    def mark_event_status(
        self,
        event_id: str,
        status: str,
        now_utc: dt.datetime,
        *,
        error: str | None = None,
    ) -> None:
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            if error is not None:
                self._conn.execute(
                    "UPDATE events SET status = ?, updated_utc = ?, error = ? WHERE event_id = ?",
                    (status, now_s, error, event_id),
                )
            else:
                self._conn.execute(
                    "UPDATE events SET status = ?, updated_utc = ? WHERE event_id = ?",
                    (status, now_s, event_id),
                )
            self._conn.execute("COMMIT")

    def query_news_pit(
        self,
        as_of_utc: dt.datetime,
        query: str = "",
        symbol: str = "",
        hours: int = 48,
        limit: int = 25,
    ) -> list[dict]:
        as_of_s = _iso(as_of_utc) or ""
        cut_s = _iso(as_of_utc - dt.timedelta(hours=hours)) or ""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM news_items
                WHERE received_utc <= ?
                  AND (published_utc IS NULL OR published_utc <= ?)
                  AND COALESCE(published_utc, received_utc) >= ?
                ORDER BY COALESCE(published_utc, received_utc) DESC
                """,
                (as_of_s, as_of_s, cut_s),
            ).fetchall()
        words = [w.lower() for w in query.split() if w.strip()][:8]
        sym_up = symbol.strip().upper()
        out = []
        for r in rows:
            mapped = release_guard.filter_allowed(_jload(r["mapped_etfs_json"], []))
            raw_t = release_guard.filter_allowed(_jload(r["raw_tickers_json"], []))
            if sym_up and (release_guard.is_excluded(sym_up) or (sym_up not in mapped and sym_up not in [t.upper() for t in raw_t])):
                continue
            hay = f"{r['title']} {r['summary']}".lower()
            if words and not any(w in hay for w in words):
                continue
            out.append(
                {
                    "id": r["news_id"],
                    "source": r["source"],
                    "transport": r["transport"],
                    "published_utc": r["published_utc"],
                    "received_utc": r["received_utc"],
                    "title": r["title"],
                    "summary": r["summary"][:300],
                    "url": r["url"],
                    "raw_tickers": raw_t,
                    "mapped_etfs": mapped,
                    "match_reasons": _jload(r["match_reasons_json"], []),
                }
            )
            if len(out) >= limit:
                break
        return out

    # ------------------------------------------------------------------ research & tool calls

    @_rollback_on_error
    def create_research_run(
        self,
        research_id: str,
        event_id: str,
        trigger_type: str,
        trigger_source: str,
        as_of_utc: dt.datetime,
        started_utc: dt.datetime,
        provider: str,
        model: str,
        prompt_version: str,
        target_symbols: list[str],
        trigger_snapshot: dict,
        holdings_snapshot: dict,
        is_replay: bool = False,
        parent_research_id: str | None = None,
        latency: dict | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                INSERT INTO research_runs (
                    research_id, event_id, trigger_type, trigger_source, as_of_utc, started_utc,
                    provider, model, prompt_version, status, target_symbols_json,
                    trigger_snapshot_json, holdings_snapshot_json, is_replay, parent_research_id, latency_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?, ?, ?, ?, ?, ?)
                """,
                (
                    research_id,
                    event_id,
                    trigger_type,
                    trigger_source,
                    _iso(as_of_utc),
                    _iso(started_utc),
                    provider,
                    model,
                    prompt_version,
                    _jdump(target_symbols),
                    _jdump(trigger_snapshot),
                    _jdump(holdings_snapshot),
                    1 if is_replay else 0,
                    parent_research_id,
                    _jdump(latency or {}),
                ),
            )
            self._conn.execute("COMMIT")

    @_rollback_on_error
    def add_tool_call(
        self,
        research_id: str,
        step: int,
        tool_name: str,
        args: dict,
        why: str,
        called_utc: dt.datetime,
        duration_ms: int,
        status: str,
        result_summary: str,
        result_snapshot: object,
    ) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                INSERT INTO tool_calls (
                    research_id, step, tool_name, args_json, why, called_utc,
                    duration_ms, status, result_summary, result_snapshot_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    research_id,
                    step,
                    tool_name,
                    _jdump(args),
                    why[:240],
                    _iso(called_utc),
                    int(duration_ms),
                    status,
                    result_summary[:400],
                    _jdump(result_snapshot),
                ),
            )
            self._conn.execute("COMMIT")

    @_rollback_on_error
    def complete_research_run(
        self,
        research_id: str,
        completed_utc: dt.datetime,
        status: str,
        model: str,
        market_view: str,
        no_trade_reason: str | None,
        decisions: list[dict],
        errors: list[str],
        latency: dict,
    ) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                UPDATE research_runs
                SET completed_utc = ?, status = ?, model = ?, market_view = ?,
                    no_trade_reason = ?, decisions_json = ?, errors_json = ?, latency_json = ?
                WHERE research_id = ?
                """,
                (
                    _iso(completed_utc),
                    status,
                    model,
                    market_view,
                    no_trade_reason,
                    _jdump(decisions),
                    _jdump(errors),
                    _jdump(latency),
                    research_id,
                ),
            )
            self._conn.execute("COMMIT")

    def update_research_latency(self, research_id: str, updates: dict) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT latency_json FROM research_runs WHERE research_id = ?", (research_id,)
                ).fetchone()
                lat = _jload(row["latency_json"], {}) if row else {}
                lat.update({k: v for k, v in updates.items() if v is not None})
                self._conn.execute(
                    "UPDATE research_runs SET latency_json = ? WHERE research_id = ?",
                    (_jdump(lat), research_id),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_past_research_pit(
        self,
        before_utc: dt.datetime,
        exclude_id: str = "",
        limit: int = 10,
        *,
        pit_as_of: dt.datetime | None = None,
        exclude_replay: bool = False,
    ) -> list[dict]:
        """Past research runs started before before_utc; downtime-backfill runs are never included.

        With pit_as_of (replay), only runs completed by then, only orders created by then, and an order that was
        not yet complete at pit_as_of shows status OPEN_AT_AS_OF and no fill price (its later state is the future).
        exclude_replay (downtime backfill callers): live runs only, no historical replay runs.
        """
        before_s = _iso(before_utc) or ""
        pit_s = _iso(pit_as_of)
        pit_sql = " AND completed_utc IS NOT NULL AND completed_utc <= ?" if pit_s else ""
        if exclude_replay:
            pit_sql += " AND is_replay = 0"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM research_runs
                WHERE started_utc < ? AND research_id != ? AND trigger_source != ?{pit_sql}
                ORDER BY started_utc DESC
                LIMIT ?
                """,
                (before_s, exclude_id, BACKFILL_TRIGGER_SOURCE, *((pit_s,) if pit_s else ()), limit),
            ).fetchall()
            out = []
            for r in rows:
                if pit_s:
                    orows = []
                    for o in self._conn.execute(
                        """
                        SELECT order_ref, symbol, action, quantity, status, avg_fill_price, completed_utc FROM orders
                        WHERE research_id = ? AND created_utc <= ?
                        """,
                        (r["research_id"], pit_s),
                    ).fetchall():
                        o = dict(o)
                        done = o.pop("completed_utc")
                        if not done or done > pit_s:
                            o.update(status="OPEN_AT_AS_OF", avg_fill_price=None)
                        orows.append(o)
                else:
                    orows = self._conn.execute(
                        "SELECT order_ref, symbol, action, quantity, status, avg_fill_price FROM orders WHERE research_id = ?",
                        (r["research_id"],),
                    ).fetchall()
                out.append(
                    {
                        "research_id": r["research_id"],
                        "started_utc": r["started_utc"],
                        "trigger_type": r["trigger_type"],
                        "trigger_source": r["trigger_source"],
                        "status": r["status"],
                        "market_view": r["market_view"],
                        "decisions": practice.as_the_ai_sized(_jload(r["decisions_json"], [])),
                        "no_trade_reason": r["no_trade_reason"],
                        "orders": [dict(o) for o in orows],
                    }
                )
            return out

    def recover_uncertain_orders(self, now_utc: dt.datetime, *, grace_seconds: int = 0, only_unsendable: bool = False) -> dict:
        """Move interrupted PENDING_SEND non-replay orders to PENDING_RECONCILE so they reconcile first and never re-send.

        only_unsendable (periodic pass of a running worker; the caller holds the executor's submit lock): a row with a
        trade_authorizations row is moved only once its authorization expired more than grace_seconds ago (it can no
        longer pass verify_for_submit); a row without one only once it is older than grace_seconds."""
        grace = dt.timedelta(seconds=max(0, int(grace_seconds)))
        cutoff_dt = now_utc - grace
        cutoff_s = _iso(cutoff_dt) or ""
        note = "worker interrupted or grace elapsed while order was PENDING_SEND; reconcile required, never re-sent"
        recovered: list[str] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                rows = self._conn.execute(
                    "SELECT o.order_ref, o.created_utc, o.messages_json, a.expires_utc AS auth_expires_utc FROM orders o"
                    " LEFT JOIN trade_authorizations a ON a.auth_id = o.auth_id"
                    " WHERE o.status = 'PENDING_SEND' AND o.is_replay = 0"
                ).fetchall()
                for r in rows:
                    if only_unsendable and r["auth_expires_utc"]:
                        try:
                            if now_utc - settings.parse_utc(r["auth_expires_utc"]) <= grace:
                                continue  # its authorization can still be used by a queued submit
                        except (TypeError, ValueError):
                            pass  # unreadable expiry: fall back to the age rule below
                        else:
                            r = {**dict(r), "created_utc": None}  # expired past the grace: move it
                    try:
                        created_dt = settings.parse_utc(r["created_utc"]) if r["created_utc"] else None
                        if created_dt is not None and created_dt > cutoff_dt:
                            continue
                    except Exception:
                        pass
                    if not order_state.check_transition("PENDING_SEND", "PENDING_RECONCILE"):
                        continue
                    msgs = _jload(r["messages_json"], [])
                    if note not in msgs:
                        msgs.append(note)
                    self._conn.execute(
                        "UPDATE orders SET status = 'PENDING_RECONCILE', messages_json = ? WHERE order_ref = ? AND status = 'PENDING_SEND'",
                        (_jdump(msgs), r["order_ref"]),
                    )
                    recovered.append(str(r["order_ref"]))
                self._conn.execute("COMMIT")
                return {"recovered_orders": len(recovered), "order_refs": recovered, "cutoff_utc": cutoff_s}
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def recover_stale_running_runs(
        self,
        now_utc: dt.datetime,
        stale_seconds: int = 300,
        *,
        active_lease_generation: int | None = None,
    ) -> dict:
        """Mark abandoned RUNNING research runs as INTERRUPTED and orphaned PROCESSING events as FAILED."""
        now_s = _iso(now_utc) or ""
        cutoff_s = _iso(now_utc - dt.timedelta(seconds=max(60, int(stale_seconds)))) or ""
        reason = "研究逾時或 worker 中斷，系統自動回收"
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if active_lease_generation is not None:
                    cur_runs = self._conn.execute(
                        """
                        UPDATE research_runs
                        SET status = 'INTERRUPTED',
                            completed_utc = COALESCE(completed_utc, ?),
                            no_trade_reason = COALESCE(no_trade_reason, ?)
                        WHERE status = 'RUNNING'
                          AND trigger_source != ?
                          AND (
                              started_utc < ?
                              OR event_id IN (
                                  SELECT event_id FROM events
                                  WHERE status = 'PROCESSING'
                                    AND (lease_generation IS NULL OR lease_generation < ?)
                              )
                          )
                        """,
                        (now_s, reason, BACKFILL_TRIGGER_SOURCE, cutoff_s, int(active_lease_generation)),
                    )
                    failed_exit = [
                        str(r["event_id"])
                        for r in self._conn.execute(
                            """
                            SELECT event_id FROM events
                            WHERE status = 'PROCESSING' AND event_type = 'POSITION_EXIT'
                              AND (updated_utc < ? OR lease_generation IS NULL OR lease_generation < ?)
                              AND event_id NOT IN (SELECT event_id FROM research_runs WHERE status = 'RUNNING')
                            """,
                            (cutoff_s, int(active_lease_generation)),
                        ).fetchall()
                    ]
                    cur_ev = self._conn.execute(
                        """
                        UPDATE events
                        SET status = 'FAILED',
                            updated_utc = ?,
                            error = COALESCE(error, 'worker interrupted while event was PROCESSING')
                        WHERE status = 'PROCESSING'
                          AND (updated_utc < ? OR lease_generation IS NULL OR lease_generation < ?)
                          AND event_id NOT IN (SELECT event_id FROM research_runs WHERE status = 'RUNNING')
                        """,
                        (now_s, cutoff_s, int(active_lease_generation)),
                    )
                else:
                    cur_runs = self._conn.execute(
                        """
                        UPDATE research_runs
                        SET status = 'INTERRUPTED',
                            completed_utc = COALESCE(completed_utc, ?),
                            no_trade_reason = COALESCE(no_trade_reason, ?)
                        WHERE status = 'RUNNING' AND started_utc < ? AND trigger_source != ?
                        """,
                        (now_s, reason, cutoff_s, BACKFILL_TRIGGER_SOURCE),
                    )
                    # after the runs UPDATE (as in the lease branch): an exit event whose run was interrupted just above
                    # is failed below in this same call, so it must be listed too
                    failed_exit = [
                        str(r["event_id"])
                        for r in self._conn.execute(
                            """
                            SELECT event_id FROM events
                            WHERE status = 'PROCESSING' AND event_type = 'POSITION_EXIT' AND updated_utc < ?
                              AND event_id NOT IN (SELECT event_id FROM research_runs WHERE status = 'RUNNING')
                            """,
                            (cutoff_s,),
                        ).fetchall()
                    ]
                    cur_ev = self._conn.execute(
                        """
                        UPDATE events
                        SET status = 'FAILED', updated_utc = ?
                        WHERE status = 'PROCESSING'
                          AND updated_utc < ?
                          AND event_id NOT IN (SELECT event_id FROM research_runs WHERE status = 'RUNNING')
                        """,
                        (now_s, cutoff_s),
                    )
                self._conn.execute("COMMIT")
                return {
                    "recovered_runs": cur_runs.rowcount,
                    "recovered_events": cur_ev.rowcount,
                    "failed_exit_event_ids": failed_exit,
                    "cutoff_utc": cutoff_s,
                }
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ holdings & reservations & orders

    @_rollback_on_error
    def save_holdings_snapshot(self, snap: dict) -> int:
        """Store a snapshot. In a practice run it is first converted IN PLACE to the practice account (practice.apply),
        here because every reader and every order size goes through a saved snapshot."""
        practice.apply(self, snap)
        vals = dict(snap.get("values") or snap.get("account_values") or {})
        if snap.get("currency_info"):
            vals["_currency_info"] = snap["currency_info"]
        if snap.get("practice"):
            vals["_practice"] = snap["practice"]
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute(
                """
                INSERT INTO holdings_snapshots (
                    taken_utc, source, account_masked, port, readonly_only,
                    connection_status, connection_note, values_json, positions_json, open_orders_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _iso(snap.get("taken_utc")) or "",
                    str(snap.get("source") or "unavailable"),
                    str(snap.get("account") or ""),
                    int(snap.get("port") or 0),
                    1 if snap.get("readonly_only") else 0,
                    str(snap.get("connection_status") or "DISCONNECTED"),
                    str(snap.get("connection_note") or snap.get("note") or ""),
                    _jdump(vals),
                    _jdump(snap.get("positions") or []),
                    _jdump(snap.get("open_orders") or []),
                ),
            )
            self._conn.execute("COMMIT")
            snap_id = int(cur.lastrowid)
        if isinstance(snap, dict):
            snap["snapshot_id"] = f"snap_{snap_id}"
        self.upsert_daily_pnl_from_snapshot(snap)
        return snap_id

    def upsert_daily_pnl_from_snapshot(self, snap: dict) -> dict | None:
        """Record or update the NY trading-date daily profit row from an ibkr_paper snapshot."""
        if snap.get("source") != "ibkr_paper":
            return None
        raw_vals = snap.get("values") or snap.get("account_values") or {}
        if not raw_vals or "NetLiquidation" not in raw_vals:
            return None
        try:
            nlv = Decimal(str(raw_vals["NetLiquidation"]))
        except Exception:
            return None
        if nlv <= 0:
            return None

        taken_raw = snap.get("taken_utc") or settings.utcnow()
        taken_dt = settings.parse_utc(taken_raw)
        trade_date = taken_dt.astimezone(settings.NY).date().isoformat()
        cash = Decimal(str(raw_vals.get("TotalCashValue") or 0))
        gross_pos = Decimal(str(raw_vals.get("GrossPositionValue") or max(Decimal(0), nlv - cash)))
        realized = str(Decimal(str(raw_vals["RealizedPnL"])).quantize(Decimal("0.01"))) if "RealizedPnL" in raw_vals else None
        unrealized = str(Decimal(str(raw_vals["UnrealizedPnL"])).quantize(Decimal("0.01"))) if "UnrealizedPnL" in raw_vals else None

        ccy_info = snap.get("currency_info") or {}
        base_ccy = str(ccy_info.get("base_currency") or "USD")
        fx = str(ccy_info.get("fx_base_per_usd") or "1")
        native_nlv = (ccy_info.get("native_values") or {}).get("NetLiquidation")
        q2 = Decimal("0.01")

        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                prev_row = self._conn.execute(
                    "SELECT nlv_usd FROM daily_pnl WHERE trade_date < ? ORDER BY trade_date DESC LIMIT 1",
                    (trade_date,),
                ).fetchone()
                base_row = self._conn.execute(
                    "SELECT trade_date, nlv_usd FROM daily_pnl ORDER BY trade_date ASC LIMIT 1"
                ).fetchone()

                prev_nlv = Decimal(prev_row["nlv_usd"]) if prev_row else nlv
                if base_row and base_row["trade_date"] < trade_date:
                    baseline_nlv = Decimal(base_row["nlv_usd"])
                else:
                    baseline_nlv = nlv

                daily_pnl = (nlv - prev_nlv).quantize(q2)
                daily_pct = ((daily_pnl / prev_nlv) * Decimal(100)).quantize(q2) if prev_nlv > 0 else Decimal("0.00")
                cum_pnl = (nlv - baseline_nlv).quantize(q2)
                cum_pct = ((cum_pnl / baseline_nlv) * Decimal(100)).quantize(q2) if baseline_nlv > 0 else Decimal("0.00")

                # Count fills on this NY trade date
                fills_rows = self._conn.execute("SELECT fill_utc FROM order_fills WHERE superseded = 0").fetchall()
                fills_count = sum(
                    1
                    for fr in fills_rows
                    if settings.parse_utc(fr["fill_utc"]).astimezone(settings.NY).date().isoformat() == trade_date
                )

                row_data = {
                    "trade_date": trade_date,
                    "account_masked": str(snap.get("account") or ""),
                    "base_currency": base_ccy,
                    "nlv_usd": str(nlv.quantize(q2)),
                    "cash_usd": str(cash.quantize(q2)),
                    "positions_value_usd": str(gross_pos.quantize(q2)),
                    "prev_nlv_usd": str(prev_nlv.quantize(q2)),
                    "daily_pnl_usd": str(daily_pnl),
                    "daily_pnl_pct": str(daily_pct),
                    "cum_pnl_usd": str(cum_pnl),
                    "cum_pnl_pct": str(cum_pct),
                    "realized_pnl_usd": realized,
                    "unrealized_pnl_usd": unrealized,
                    "fills_count": fills_count,
                    "native_nlv": str(native_nlv) if native_nlv is not None else None,
                    "fx_base_per_usd": fx,
                    "updated_utc": _iso(taken_dt) or "",
                }
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO daily_pnl (
                        trade_date, account_masked, base_currency, nlv_usd, cash_usd, positions_value_usd,
                        prev_nlv_usd, daily_pnl_usd, daily_pnl_pct, cum_pnl_usd, cum_pnl_pct,
                        realized_pnl_usd, unrealized_pnl_usd, fills_count, native_nlv, fx_base_per_usd, updated_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row_data["trade_date"],
                        row_data["account_masked"],
                        row_data["base_currency"],
                        row_data["nlv_usd"],
                        row_data["cash_usd"],
                        row_data["positions_value_usd"],
                        row_data["prev_nlv_usd"],
                        row_data["daily_pnl_usd"],
                        row_data["daily_pnl_pct"],
                        row_data["cum_pnl_usd"],
                        row_data["cum_pnl_pct"],
                        row_data["realized_pnl_usd"],
                        row_data["unrealized_pnl_usd"],
                        row_data["fills_count"],
                        row_data["native_nlv"],
                        row_data["fx_base_per_usd"],
                        row_data["updated_utc"],
                    ),
                )
                self._conn.execute("COMMIT")
                return row_data
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def backfill_daily_pnl_from_snapshots(self) -> None:
        with self._lock:
            n = self._conn.execute("SELECT COUNT(*) FROM daily_pnl").fetchone()[0]
            if n > 0:
                return
            rows = self._conn.execute(
                "SELECT * FROM holdings_snapshots WHERE source = 'ibkr_paper' ORDER BY taken_utc ASC, id ASC"
            ).fetchall()
        for r in rows:
            vals = _jload(r["values_json"], {})
            ccy_info = vals.pop("_currency_info", None) if isinstance(vals, dict) else None
            if isinstance(vals, dict):
                vals.pop("_practice", None)
            self.upsert_daily_pnl_from_snapshot(
                {
                    "source": r["source"],
                    "account": r["account_masked"],
                    "taken_utc": r["taken_utc"],
                    "currency_info": ccy_info or {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
                    "values": vals,
                }
            )

    def list_daily_pnl(self, limit: int = 90) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM daily_pnl ORDER BY trade_date DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _snapshot_row_to_dict(row: sqlite3.Row) -> dict:
        vals = _jload(row["values_json"], {})
        ccy_info = vals.pop("_currency_info", None) if isinstance(vals, dict) else None
        practice_info = vals.pop("_practice", None) if isinstance(vals, dict) else None
        return {
            "practice": practice_info,
            "id": row["id"],
            "snapshot_id": f"snap_{row['id']}",
            "taken_utc": row["taken_utc"],
            "source": row["source"],
            "account": row["account_masked"],
            "port": row["port"],
            "readonly_only": bool(row["readonly_only"]),
            "connection_status": row["connection_status"],
            "connection_note": row["connection_note"],
            "currency_info": ccy_info or {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}},
            "values": vals,
            "positions": _jload(row["positions_json"], []),
            "open_orders": _jload(row["open_orders_json"], []),
        }

    def latest_holdings_snapshot(self) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM holdings_snapshots ORDER BY id DESC LIMIT 1").fetchone()
            return self._snapshot_row_to_dict(row) if row is not None else None

    def last_connected_snapshot_at_or_before(self, utc: dt.datetime) -> dict | None:
        """Newest CONNECTED ibkr_paper snapshot taken at or before `utc` (ISO strings sort chronologically)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM holdings_snapshots WHERE source = 'ibkr_paper' AND connection_status = 'CONNECTED' "
                "AND taken_utc <= ? ORDER BY taken_utc DESC, id DESC LIMIT 1",
                (_iso(utc),),
            ).fetchone()
            return self._snapshot_row_to_dict(row) if row is not None else None

    def first_connected_snapshot_at_or_after(self, utc: dt.datetime) -> dict | None:
        """Oldest CONNECTED ibkr_paper snapshot taken at or after `utc`; read-only."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM holdings_snapshots WHERE source = 'ibkr_paper' AND connection_status = 'CONNECTED' "
                "AND taken_utc >= ? ORDER BY taken_utc ASC, id ASC LIMIT 1",
                (_iso(utc),),
            ).fetchone()
            return self._snapshot_row_to_dict(row) if row is not None else None

    def get_position_watermark_row(self, symbol: str, entry_key: str) -> tuple[Decimal, dt.datetime] | None:
        """(high_price, updated_utc) of a stored watermark, or None; read-only."""
        with self._lock:
            row = self._conn.execute(
                "SELECT high_price, updated_utc FROM position_watermarks WHERE symbol = ? AND entry_key = ?",
                (symbol.upper(), str(entry_key)),
            ).fetchone()
        if not row or not row["high_price"] or not row["updated_utc"]:
            return None
        return Decimal(str(row["high_price"])), settings.parse_utc(row["updated_utc"])

    def list_events_by_type(self, event_type: str) -> list[dict]:
        """Events of one type, oldest received first; read-only."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM events WHERE event_type = ? ORDER BY received_utc ASC", (event_type,)
            ).fetchall()
            return [d for d in (self._row_to_event(r) for r in rows) if d is not None]

    # ------------------------------------------------------------------ downtime backfill
    def set_heartbeat(self, now_utc: dt.datetime) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO desk_heartbeat (name, last_connected_poll_utc) VALUES ('desk', ?) "
                "ON CONFLICT(name) DO UPDATE SET last_connected_poll_utc = excluded.last_connected_poll_utc",
                (_iso(now_utc),),
            )

    def get_heartbeat(self) -> dt.datetime | None:
        with self._lock:
            row = self._conn.execute("SELECT last_connected_poll_utc FROM desk_heartbeat WHERE name = 'desk'").fetchone()
        return settings.parse_utc(row["last_connected_poll_utc"]) if row else None

    def upsert_outage(self, row: dict) -> None:
        now_s = _iso(row.get("updated_utc")) or _iso(settings.utcnow()) or ""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO downtime_outages (
                    outage_id, gap_start_utc, gap_end_utc, detected_utc, basis, status, note, created_utc, updated_utc,
                    after_from_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(outage_id) DO UPDATE SET
                    gap_start_utc = excluded.gap_start_utc, gap_end_utc = excluded.gap_end_utc,
                    basis = excluded.basis, status = excluded.status, note = excluded.note,
                    updated_utc = excluded.updated_utc,
                    after_from_utc = COALESCE(excluded.after_from_utc, downtime_outages.after_from_utc)
                """,
                (
                    str(row["outage_id"]),
                    _iso(row["gap_start_utc"]) or "",
                    _iso(row["gap_end_utc"]) or "",
                    _iso(row.get("detected_utc")) or now_s,
                    row.get("basis"),
                    str(row.get("status") or "DETECTED"),
                    row.get("note"),
                    _iso(row.get("created_utc")) or now_s,
                    now_s,
                    _iso(row.get("after_from_utc")),
                ),
            )

    def requeue_outage(
        self, outage_id: str, *, from_statuses: tuple[str, ...], now_utc: dt.datetime, max_retries: int | None = None
    ) -> bool:
        """Set one downtime_outages row back to PENDING if its status is still one of from_statuses (one conditional
        UPDATE). With max_retries, only while retry_count < max_retries; the retry is then counted (retry_count + 1,
        last_retry_utc = now). True when the row was changed."""
        if not from_statuses:
            return False
        now_s = _iso(now_utc)
        marks = ", ".join("?" for _ in from_statuses)
        with self._lock:
            if max_retries is None:
                cur = self._conn.execute(
                    f"UPDATE downtime_outages SET status = 'PENDING', updated_utc = ? WHERE outage_id = ? AND status IN ({marks})",
                    (now_s, str(outage_id), *from_statuses),
                )
            else:
                cur = self._conn.execute(
                    f"""
                    UPDATE downtime_outages
                    SET status = 'PENDING', retry_count = CAST(COALESCE(retry_count, '0') AS INTEGER) + 1,
                        last_retry_utc = ?, updated_utc = ?
                    WHERE outage_id = ? AND status IN ({marks}) AND CAST(COALESCE(retry_count, '0') AS INTEGER) < ?
                    """,
                    (now_s, now_s, str(outage_id), *from_statuses, int(max_retries)),
                )
        return bool(cur.rowcount)

    def insert_downtime_exit(self, row: dict) -> int | None:
        """Insert one replayed exit; None when (outage, symbol, reason, ny_date) already exists."""
        now_s = _iso(row.get("created_utc")) or _iso(settings.utcnow()) or ""
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO downtime_exits (
                    outage_id, symbol, entry_order_ref, quantity, avg_cost, reason_code, ny_date,
                    trigger_utc, decision_utc, trigger_detail, research_id, decision, status, fill_utc, fill_price,
                    fill_basis, bars_source, prompt_version, model, close_order_ref, close_status,
                    source_mode, created_utc, updated_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(row["outage_id"]),
                    str(row["symbol"]).upper(),
                    row.get("entry_order_ref"),
                    None if row.get("quantity") is None else str(row["quantity"]),
                    None if row.get("avg_cost") is None else str(row["avg_cost"]),
                    str(row["reason_code"]),
                    str(row["ny_date"]),
                    _iso(row.get("trigger_utc")),
                    _iso(row.get("decision_utc")),
                    row.get("trigger_detail"),
                    row.get("research_id"),
                    row.get("decision"),
                    str(row.get("status") or "PENDING"),
                    _iso(row.get("fill_utc")),
                    None if row.get("fill_price") is None else str(row["fill_price"]),
                    row.get("fill_basis"),
                    row.get("bars_source"),
                    row.get("prompt_version"),
                    row.get("model"),
                    row.get("close_order_ref"),
                    row.get("close_status"),
                    str(row.get("source_mode") or "backfill"),
                    now_s,
                    now_s,
                ),
            )
            return int(cur.lastrowid) if cur.rowcount else None

    _DOWNTIME_EXIT_COLS = frozenset(
        {
            "entry_order_ref", "quantity", "avg_cost", "trigger_utc", "decision_utc", "trigger_detail", "research_id", "decision",
            "status", "fill_utc", "fill_price", "fill_basis", "bars_source", "prompt_version", "model",
            "close_order_ref", "close_status", "source_mode",
        }
    )

    def update_downtime_exit(self, row_id: int, **fields) -> None:
        bad = set(fields) - self._DOWNTIME_EXIT_COLS
        if bad:
            raise ValueError(f"unknown downtime_exits columns: {sorted(bad)}")
        if not fields:
            return
        vals = []
        for k, v in fields.items():
            if k in ("trigger_utc", "fill_utc"):
                vals.append(_iso(v))
            elif isinstance(v, (Decimal, int, float)) and not isinstance(v, bool):
                vals.append(str(v))
            else:
                vals.append(v)
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._conn.execute(
                f"UPDATE downtime_exits SET {sets}, updated_utc = ? WHERE id = ?",
                (*vals, _iso(settings.utcnow()), int(row_id)),
            )

    def list_downtime_exits(self, statuses: tuple[str, ...] | None = None) -> list[dict]:
        with self._lock:
            if statuses:
                marks = ", ".join("?" for _ in statuses)
                rows = self._conn.execute(
                    f"SELECT * FROM downtime_exits WHERE status IN ({marks}) ORDER BY id ASC", tuple(statuses)
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM downtime_exits ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]

    def list_downtime_outages(self, statuses: tuple[str, ...] | None = None) -> list[dict]:
        """downtime_outages rows (optionally only these statuses), oldest gap first; read-only."""
        with self._lock:
            if statuses:
                marks = ", ".join("?" for _ in statuses)
                rows = self._conn.execute(
                    f"SELECT * FROM downtime_outages WHERE status IN ({marks}) ORDER BY gap_start_utc ASC, outage_id ASC",
                    tuple(statuses),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM downtime_outages ORDER BY gap_start_utc ASC, outage_id ASC").fetchall()
        return [dict(r) for r in rows]

    def get_downtime_outage_gaps(self, outage_ids) -> dict[str, dict]:
        """outage_id -> {"gap_start_utc", "gap_end_utc"}; read-only."""
        ids = sorted(set(outage_ids))
        if not ids:
            return {}
        marks = ", ".join("?" for _ in ids)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT outage_id, gap_start_utc, gap_end_utc FROM downtime_outages WHERE outage_id IN ({marks})",
                tuple(ids),
            ).fetchall()
        return {r["outage_id"]: {"gap_start_utc": r["gap_start_utc"], "gap_end_utc": r["gap_end_utc"]} for r in rows}

    def get_order_created_utc(self, order_refs) -> dict[str, str]:
        """order_ref -> created_utc for the refs that exist; read-only."""
        refs = sorted({str(r) for r in order_refs if r})
        out: dict[str, str] = {}
        with self._lock:
            for i in range(0, len(refs), 500):
                part = refs[i : i + 500]
                marks = ", ".join("?" for _ in part)
                for r in self._conn.execute(
                    f"SELECT order_ref, created_utc FROM orders WHERE order_ref IN ({marks})", tuple(part)
                ).fetchall():
                    out[r["order_ref"]] = r["created_utc"]
        return out

    def connected_snapshot_times_inside(self, start_utc: dt.datetime, end_utc: dt.datetime) -> list[dt.datetime]:
        """Times of CONNECTED ibkr_paper snapshots taken strictly between the two times, oldest first; read-only.

        The SQL range is widened by a day (taken_utc is stored as written) and the strict test is on parsed times."""
        lo = _iso(start_utc - dt.timedelta(days=1))
        hi = _iso(end_utc + dt.timedelta(days=1))
        with self._lock:
            rows = self._conn.execute(
                "SELECT taken_utc FROM holdings_snapshots WHERE source = 'ibkr_paper' AND connection_status = 'CONNECTED' "
                "AND taken_utc >= ? AND taken_utc <= ? ORDER BY taken_utc ASC, id ASC",
                (lo, hi),
            ).fetchall()
        out: list[dt.datetime] = []
        for r in rows:
            try:
                t = settings.parse_utc(r["taken_utc"])
            except (TypeError, ValueError):
                continue
            if start_utc < t < end_utc:
                out.append(t)
        return out

    def get_position_watermark(self, symbol: str, entry_key: str) -> Decimal | None:
        """Stored high watermark of an open position; read-only twin of update_position_watermark."""
        with self._lock:
            row = self._conn.execute(
                "SELECT high_price FROM position_watermarks WHERE symbol = ? AND entry_key = ?",
                (symbol.upper(), str(entry_key)),
            ).fetchone()
        return Decimal(str(row["high_price"])) if row and row["high_price"] else None

    def get_latest_mark(self, symbol: str) -> dict | None:
        """Most recent mark the exit monitor stored for a symbol: {"price", "source", "utc"}; read-only."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT last_mark_price, last_mark_source, last_mark_utc FROM position_watermarks
                WHERE symbol = ? AND last_mark_utc IS NOT NULL ORDER BY last_mark_utc DESC LIMIT 1
                """,
                (symbol.upper(),),
            ).fetchone()
        if not row or not row["last_mark_price"]:
            return None
        return {"price": row["last_mark_price"], "source": row["last_mark_source"], "utc": row["last_mark_utc"]}

    def update_position_watermark(
        self,
        symbol: str,
        entry_key: str,
        mark_price: Decimal,
        avg_cost: Decimal,
        now_utc: dt.datetime,
        mark_source: str | None = None,
    ) -> Decimal:
        """Persist and return the highest seen price for an open position (high watermark)."""
        sym = symbol.upper()
        key = str(entry_key or f"cost:{avg_cost}")
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT high_price FROM position_watermarks WHERE symbol = ? AND entry_key = ?",
                    (sym, key),
                ).fetchone()
                prev = Decimal(str(row["high_price"])) if row and row["high_price"] else Decimal("0")
                peak = max(prev, avg_cost, mark_price)
                self._conn.execute(
                    """
                    INSERT INTO position_watermarks (
                        symbol, entry_key, high_price, updated_utc, last_mark_price, last_mark_source, last_mark_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol, entry_key) DO UPDATE SET
                        high_price = excluded.high_price,
                        updated_utc = excluded.updated_utc,
                        last_mark_price = excluded.last_mark_price,
                        last_mark_source = excluded.last_mark_source,
                        last_mark_utc = excluded.last_mark_utc
                    """,
                    (sym, key, str(peak), now_s, str(mark_price), mark_source, now_s),
                )
                self._conn.execute("COMMIT")
                return peak
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @_rollback_on_error
    def record_risk_check(self, row: dict) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                INSERT INTO risk_checks (
                    risk_id, research_id, event_id, intent_key, symbol, action, execution_policy,
                    checked_utc, approved, decision_status, reasons_json, planned_qty,
                    ref_price, limit_price, reserved_notional, reserved_sell_qty,
                    quote_snapshot_json, account_snapshot_json, expires_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["risk_id"],
                    row["research_id"],
                    row["event_id"],
                    row["intent_key"],
                    row["symbol"],
                    row["action"],
                    row["execution_policy"],
                    _iso(row["checked_utc"]),
                    1 if row["approved"] else 0,
                    row["decision_status"],
                    _jdump(row.get("reasons") or []),
                    int(row.get("planned_qty") or 0),
                    row.get("ref_price"),
                    row.get("limit_price"),
                    str(row.get("reserved_notional") or "0"),
                    int(row.get("reserved_sell_qty") or 0),
                    _jdump(row.get("quote_snapshot")),
                    _jdump(row.get("account_snapshot")),
                    _iso(row.get("expires_utc")),
                ),
            )
            self._conn.execute("COMMIT")

    def reserve_and_create_order(
        self,
        risk_row: dict,
        intent_key: str,
        order_ref: str,
        account_masked: str,
        port: int,
        symbol: str,
        action: str,
        order_type: str,
        tif: str,
        sizing_price: Decimal,
        decision_ref_price: Decimal | None,
        limit_price: Decimal | None,
        nlv: Decimal,
        available_funds: Decimal,
        held_qty: Decimal,
        broker_open_orders: list[dict],
        requested_size_pct: Decimal,
        proposed_qty: int | None,
        max_symbol_pct: int,
        max_total_buy_pct: int,
        now_utc: dt.datetime,
        cancel_after_utc: dt.datetime | None,
        target_session_date: str | None,
        is_replay: bool = False,
        source_mode: str | None = None,
        issue_auth_fn: Callable[[int, Decimal, dict], authz.AuthorizedTradeIntent] | None = None,
        buy_caps_hook: object | None = None,
        buy_cost_check: Callable[[int, Decimal], str | None] | None = None,
        _test_only_skip_buy_caps: bool = False,
    ) -> dict:
        """Atomically evaluate active reservations and reserve BUY cash or SELL qty. A BUY with `buy_caps_hook` (built by
        risk.py, buy_caps_wiring.build_hook) is also capped by the Phase 4 caps; a SELL never passes one."""
        now_s = _iso(now_utc) or ""
        placeholders = ",".join("?" for _ in ACTIVE_ORDER_STATUSES)
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing_intent = self._conn.execute(
                    "SELECT order_ref, status FROM orders WHERE intent_key = ?", (intent_key,)
                ).fetchone()
                if existing_intent:
                    res = {
                        **risk_row,
                        "approved": False,
                        "decision_status": "REJECTED_DUPLICATE_INTENT",
                        "reasons": [f"duplicate intent {intent_key} (existing {existing_intent['order_ref']}: {existing_intent['status']})"],
                        "planned_qty": 0,
                    }
                    self._insert_risk_tx(res)
                    self._conn.execute("COMMIT")
                    return {"approved": False, "risk": res, "order": None}

                active_rows = self._conn.execute(
                    f"SELECT * FROM orders WHERE status IN ({placeholders})", ACTIVE_ORDER_STATUSES
                ).fetchall()

                # Sum active DB reservations (using remaining ratio for partial fills)
                reserved_buy_total = Decimal("0")
                reserved_buy_sym = Decimal("0")
                reserved_sell_sym = Decimal("0")
                active_refs = set()
                for r in active_rows:
                    active_refs.add(r["order_ref"])
                    rem_ratio = (
                        Decimal(r["remaining_qty"]) / Decimal(r["quantity"])
                        if r["quantity"] > 0
                        else Decimal("0")
                    )
                    if r["action"] == "BUY":
                        res_amt = Decimal(str(r["reserved_notional"] or "0")) * rem_ratio
                        reserved_buy_total += res_amt
                        if r["symbol"] == symbol:
                            reserved_buy_sym += res_amt
                    elif r["action"] == "SELL" and r["symbol"] == symbol:
                        reserved_sell_sym += Decimal(r["remaining_qty"])

                # Also account for unmanaged external broker open orders not tracked in our DB
                for bo in broker_open_orders:
                    bo_ref = str(bo.get("order_ref") or "")
                    if bo_ref and bo_ref in active_refs:
                        continue
                    bo_qty = Decimal(str(bo.get("quantity") or "0"))
                    bo_px = Decimal(str(bo.get("limit_price") or sizing_price or "0"))
                    if bo.get("action") == "BUY":
                        est = bo_qty * bo_px
                        reserved_buy_total += est
                        if bo.get("symbol") == symbol:
                            reserved_buy_sym += est
                    elif bo.get("action") == "SELL" and bo.get("symbol") == symbol:
                        reserved_sell_sym += bo_qty

                qty = 0
                reserved_notional = Decimal("0")
                reserved_sell_qty = 0
                reject_reasons: list[str] = []

                if action == "BUY":
                    budget_cap = min(available_funds, nlv * Decimal(max_total_buy_pct) / Decimal(100))
                    avail_budget = max(Decimal("0"), budget_cap - reserved_buy_total)
                    sym_cap = nlv * Decimal(max_symbol_pct) / Decimal(100)
                    held_val = max(held_qty, Decimal("0")) * sizing_price
                    sym_room = max(Decimal("0"), sym_cap - held_val - reserved_buy_sym)
                    req_notional = nlv * requested_size_pct / Decimal(100)
                    if proposed_qty is not None and proposed_qty > 0:
                        req_notional = min(req_notional, Decimal(proposed_qty) * sizing_price)
                    notional = min(req_notional, avail_budget, sym_room)
                    if sizing_price <= 0:
                        reject_reasons.append("定價價格無效 (<= 0)")
                    else:
                        qty = int((notional / sizing_price).to_integral_value(rounding=ROUND_DOWN))
                    if buy_caps_hook is None and not _test_only_skip_buy_caps:  # a BUY without the caps is refused
                        reject_reasons.append(f"{buy_caps_wiring.HOOK_MISSING}: no BUY caps inputs were passed to the reservation")
                    if buy_caps_hook is not None and qty >= 1 and not reject_reasons:  # Phase 4 BUY caps (never raises)
                        caps = buy_caps_wiring.evaluate_in_tx(
                            self._conn,
                            buy_caps_hook,
                            risk_id=str(risk_row["risk_id"]),
                            order_ref=order_ref,
                            symbol=symbol,
                            sizing_price=sizing_price,
                            nlv=nlv,
                            held_qty=held_qty,
                            requested_size_pct=requested_size_pct,
                            proposed_qty=proposed_qty,
                            avail_budget=avail_budget,
                            sym_room=sym_room,
                            active_rows=active_rows,
                            broker_open_orders=broker_open_orders,
                            now_utc=now_utc,
                        )
                        qty = min(qty, caps.qty)  # reserved_notional and the authorization below use this final qty
                        reject_reasons.extend(caps.refusals)
                    if buy_cost_check is not None and qty >= 1 and not reject_reasons:  # on the final share count
                        too_dear = buy_cost_check(qty, sizing_price)
                        if too_dear:
                            reject_reasons.append(too_dear)
                    if qty < 1 and not reject_reasons:
                        reject_reasons.append(
                            f"可用資金或單檔 25% 上限不足 (剩餘預算 USD {avail_budget.quantize(Decimal('0.01'))}, "
                            f"單檔餘額 USD {sym_room.quantize(Decimal('0.01'))})"
                        )
                    else:
                        reserved_notional = (Decimal(qty) * sizing_price).quantize(Decimal("0.01"))
                elif action == "SELL":
                    sellable = max(Decimal("0"), held_qty - reserved_sell_sym)
                    target = Decimal(proposed_qty) if (proposed_qty is not None and proposed_qty > 0) else sellable
                    qty = int(min(target, sellable).to_integral_value(rounding=ROUND_DOWN))
                    if qty < 1:
                        reject_reasons.append(f"無可賣出持倉 (持有 {held_qty}, 在途賣單 {reserved_sell_sym})")
                    else:
                        reserved_sell_qty = qty
                else:
                    reject_reasons.append(f"不支援的行動 {action}")

                if reject_reasons or is_replay:
                    if action == "BUY":  # a caps record that passed is no longer an order: final_qty 0
                        buy_caps_wiring.mark_refused(self._conn, risk_id=str(risk_row["risk_id"]), reason=(reject_reasons or ["replay"])[-1])
                    if is_replay and "歷史回放模式禁止送單" not in reject_reasons:
                        reject_reasons.append("歷史回放模式禁止送單")
                    res = {
                        **risk_row,
                        "approved": False,
                        "decision_status": "REJECTED",
                        "reasons": reject_reasons,
                        "planned_qty": 0,
                        "reserved_notional": "0",
                        "reserved_sell_qty": 0,
                    }
                    self._insert_risk_tx(res)
                    self._conn.execute("COMMIT")
                    return {"approved": False, "risk": res, "order": None, "intent": None}

                res = {
                    **risk_row,
                    "approved": True,
                    "decision_status": "APPROVED",
                    "reasons": risk_row.get("reasons") or ["passed independent risk checks"],
                    "planned_qty": qty,
                    "reserved_notional": str(reserved_notional),
                    "reserved_sell_qty": reserved_sell_qty,
                }

                eff_source = source_mode or ("replay" if is_replay else None)
                intent: authz.AuthorizedTradeIntent | None = None
                if issue_auth_fn is not None:
                    try:
                        intent = issue_auth_fn(qty, reserved_notional, res)
                    except authz.AuthorizationError as exc:
                        if action == "BUY":  # the caps record must not show an order that was never authorized
                            buy_caps_wiring.mark_refused(self._conn, risk_id=str(risk_row["risk_id"]), reason=str(exc))
                        rej = {
                            **risk_row,
                            "approved": False,
                            "decision_status": "REJECTED",
                            "reasons": [str(exc)],
                            "planned_qty": 0,
                            "reserved_notional": "0",
                            "reserved_sell_qty": 0,
                        }
                        self._insert_risk_tx(rej)
                        self._conn.execute("COMMIT")
                        return {"approved": False, "risk": rej, "order": None, "intent": None}
                    eff_source = intent.source_mode

                self._insert_risk_tx(res)

                if intent is not None:
                    rec = intent.to_record()
                    self._conn.execute(
                        """
                        INSERT INTO trade_authorizations (
                            auth_id, order_ref, intent_key, symbol, action, quantity, order_type, tif,
                            limit_price, source_mode, config_hash, position_epoch, snapshot_id,
                            quote_id, risk_check_id, issued_utc, expires_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rec["auth_id"],
                            rec["order_ref"],
                            rec["intent_key"],
                            rec["symbol"],
                            rec["action"],
                            rec["quantity"],
                            rec["order_type"],
                            rec["tif"],
                            rec["limit_price"],
                            rec["source_mode"],
                            rec["config_hash"],
                            rec["position_epoch"],
                            rec["snapshot_id"],
                            rec["quote_id"],
                            rec["risk_check_id"],
                            rec["issued_utc"],
                            rec["expires_utc"],
                        ),
                    )

                order_row = {
                    "order_ref": order_ref,
                    "intent_key": intent_key,
                    "risk_id": res["risk_id"],
                    "research_id": res["research_id"],
                    "event_id": res["event_id"],
                    "account_masked": account_masked,
                    "port": port,
                    "symbol": symbol,
                    "action": action,
                    "order_type": order_type,
                    "tif": tif,
                    "quantity": qty,
                    "decision_ref_price": str(decision_ref_price) if decision_ref_price is not None else None,
                    "limit_price": str(limit_price) if limit_price is not None else None,
                    "reserved_notional": str(reserved_notional),
                    "broker_order_id": None,
                    "status": "PENDING_SEND",
                    "filled_qty": 0,
                    "remaining_qty": qty,
                    "avg_fill_price": None,
                    "created_utc": now_s,
                    "sent_utc": None,
                    "broker_ack_utc": None,
                    "first_fill_utc": None,
                    "completed_utc": None,
                    "cancel_after_utc": _iso(cancel_after_utc),
                    "target_session_date": target_session_date,
                    "messages": [],
                    "is_replay": False,
                    "source_mode": eff_source,
                    "auth_id": intent.auth_id if intent is not None else None,
                    "position_epoch": intent.position_epoch if intent is not None else None,
                    "snapshot_id": intent.snapshot_id if intent is not None else None,
                    "quote_id": intent.quote_id if intent is not None else None,
                    "config_hash": intent.config_hash if intent is not None else None,
                }
                self._conn.execute(
                    """
                    INSERT INTO orders (
                        order_ref, intent_key, risk_id, research_id, event_id, account_masked, port,
                        symbol, action, order_type, tif, quantity, decision_ref_price, limit_price,
                        reserved_notional, broker_order_id, status, filled_qty, remaining_qty,
                        avg_fill_price, created_utc, sent_utc, broker_ack_utc, first_fill_utc,
                        completed_utc, cancel_after_utc, target_session_date, messages_json, is_replay,
                        source_mode, auth_id, position_epoch, snapshot_id, quote_id, config_hash
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 'PENDING_SEND', 0, ?, NULL, ?,
                        NULL, NULL, NULL, NULL, ?, ?, '[]', 0, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        order_row["order_ref"],
                        order_row["intent_key"],
                        order_row["risk_id"],
                        order_row["research_id"],
                        order_row["event_id"],
                        order_row["account_masked"],
                        order_row["port"],
                        order_row["symbol"],
                        order_row["action"],
                        order_row["order_type"],
                        order_row["tif"],
                        order_row["quantity"],
                        order_row["decision_ref_price"],
                        order_row["limit_price"],
                        order_row["reserved_notional"],
                        order_row["remaining_qty"],
                        order_row["created_utc"],
                        order_row["cancel_after_utc"],
                        order_row["target_session_date"],
                        order_row["source_mode"],
                        order_row["auth_id"],
                        order_row["position_epoch"],
                        order_row["snapshot_id"],
                        order_row["quote_id"],
                        order_row["config_hash"],
                    ),
                )
                self._conn.execute("COMMIT")
                return {"approved": True, "risk": res, "order": order_row, "intent": intent}
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def _insert_risk_tx(self, row: dict) -> None:
        self._conn.execute(
            """
            INSERT INTO risk_checks (
                risk_id, research_id, event_id, intent_key, symbol, action, execution_policy,
                checked_utc, approved, decision_status, reasons_json, planned_qty,
                ref_price, limit_price, reserved_notional, reserved_sell_qty,
                quote_snapshot_json, account_snapshot_json, expires_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["risk_id"],
                row["research_id"],
                row["event_id"],
                row["intent_key"],
                row["symbol"],
                row["action"],
                row["execution_policy"],
                _iso(row["checked_utc"]),
                1 if row["approved"] else 0,
                row["decision_status"],
                _jdump(row.get("reasons") or []),
                int(row.get("planned_qty") or 0),
                row.get("ref_price"),
                row.get("limit_price"),
                str(row.get("reserved_notional") or "0"),
                int(row.get("reserved_sell_qty") or 0),
                _jdump(row.get("quote_snapshot")),
                _jdump(row.get("account_snapshot")),
                _iso(row.get("expires_utc")),
            ),
        )

    def update_order_state(
        self,
        order_ref: str,
        *,
        status: str | None = None,
        broker_order_id: int | None = None,
        sent_utc: dt.datetime | str | None = None,
        broker_ack_utc: dt.datetime | str | None = None,
        completed_utc: dt.datetime | str | None = None,
        filled_qty: int | None = None,
        remaining_qty: int | None = None,
        avg_fill_price: str | None = None,
        messages: list[str] | None = None,
        cancel_requested_utc: dt.datetime | str | None = None,
        terminal_confirmed_utc: dt.datetime | str | None = None,
        cancel_reason: str | None = None,
    ) -> bool:
        """Write order fields. Every status change goes through order_state.check_transition: an illegal one (e.g. any
        change out of a terminal status, or CANCEL_REQUESTED back to working) is refused and logged; the status, the
        completion times and the caller's messages are then left as they are (a refusal note is appended) and only the
        broker identifiers / times are written. Returns False when the row is missing or the status change was refused."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT * FROM orders WHERE order_ref = ?", (order_ref,)).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return False
                current = row["status"]
                target = status or current
                legal = order_state.check_transition(current, target)
                old_messages = _jload(row["messages_json"], [])
                if legal:
                    new_messages = messages if messages is not None else old_messages
                else:
                    note = f"refused status change {current} -> {target}"
                    if messages:
                        note += f" ({str(messages[0])[:200]})"
                    new_messages = [*old_messages, note]
                    logger.warning("order %s: %s", order_ref, note)
                    target = current
                    completed_utc = terminal_confirmed_utc = None
                    filled_qty = remaining_qty = None
                    avg_fill_price = None
                self._conn.execute(
                    """
                    UPDATE orders
                    SET status = ?,
                        broker_order_id = COALESCE(?, broker_order_id),
                        sent_utc = COALESCE(?, sent_utc),
                        broker_ack_utc = COALESCE(?, broker_ack_utc),
                        completed_utc = COALESCE(?, completed_utc),
                        filled_qty = COALESCE(?, filled_qty),
                        remaining_qty = COALESCE(?, remaining_qty),
                        avg_fill_price = COALESCE(?, avg_fill_price),
                        messages_json = ?,
                        cancel_requested_utc = COALESCE(cancel_requested_utc, ?),
                        terminal_confirmed_utc = COALESCE(terminal_confirmed_utc, ?),
                        cancel_reason = COALESCE(cancel_reason, ?)
                    WHERE order_ref = ?
                    """,
                    (
                        target,
                        broker_order_id,
                        _iso(sent_utc),
                        _iso(broker_ack_utc),
                        _iso(completed_utc),
                        filled_qty,
                        remaining_qty,
                        avg_fill_price,
                        _jdump(new_messages),
                        _iso(cancel_requested_utc) if legal else None,
                        _iso(terminal_confirmed_utc),
                        cancel_reason if legal else None,
                        order_ref,
                    ),
                )
                self._conn.execute("COMMIT")
                return legal
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _classify_fill_commission(commission, commission_status: str | None) -> tuple[str, str | None]:
        """(commission_status, stored commission text). Only a REPORTED broker value is stored; UNAVAILABLE stores NULL
        (never 0.0). Without an explicit status (callers from before v2) the migration rule applies."""
        if commission_status is None:
            status, amount = commission_mod.classify_stored({"commission": commission})
        elif str(commission_status).strip().upper() == commission_mod.REPORTED:
            status, amount = commission_mod.classify_stored({"commission": commission, "commission_status": commission_mod.REPORTED})
        else:  # UNAVAILABLE, or ESTIMATED which is never stored as if it were real
            status, amount = commission_mod.UNAVAILABLE, None
        return status, (str(amount) if status == commission_mod.REPORTED and amount is not None else None)

    def record_fill(
        self,
        *,
        fill_id: str,
        order_ref: str,
        filled_qty: int,
        fill_price: Decimal | str,
        fill_utc: dt.datetime | str,
        commission: str | None = None,
        exchange: str = "",
        commission_status: str | None = None,
        broker_exec_id: str | None = None,
        exec_revision: int = 0,
    ) -> bool:
        """Idempotently record an execution fill and recompute the parent order. True only when a new row was inserted
        (see record_fill_ex for the full outcome)."""
        return bool(
            self.record_fill_ex(
                fill_id=fill_id,
                order_ref=order_ref,
                filled_qty=filled_qty,
                fill_price=fill_price,
                fill_utc=fill_utc,
                commission=commission,
                exchange=exchange,
                commission_status=commission_status,
                broker_exec_id=broker_exec_id,
                exec_revision=exec_revision,
            )["inserted"]
        )

    def record_fill_ex(
        self,
        *,
        fill_id: str,
        order_ref: str,
        filled_qty: int,
        fill_price: Decimal | str,
        fill_utc: dt.datetime | str,
        commission: str | None = None,
        exchange: str = "",
        commission_status: str | None = None,
        broker_exec_id: str | None = None,
        exec_revision: int = 0,
    ) -> dict:
        """Record one broker execution (schema v2).

        * Idempotent on fill_id and on (broker_exec_id, exec_revision): a repeat is never inserted twice. A repeat
          that carries a REPORTED commission upgrades a stored UNAVAILABLE commission exactly once.
        * A higher exec_revision of the same broker_exec_id (same order) supersedes the lower ones; a lower revision
          arriving later is stored already superseded. Order totals (filled_qty, remaining_qty, avg_fill_price) are
          recomputed from the latest revisions only.
        * The status change goes through order_state.apply_broker_event (EV_FILL): a terminal row is never reopened.

        Returns {"inserted", "commission_updated", "status", "needs_reconciliation", "anomaly", "reason"}; anomaly is
        set for an over-fill, an execution id reused across orders, a missing order or a refused transition."""
        fill_s = _iso(fill_utc) or ""
        px_str = str(fill_price)
        base = str(broker_exec_id or fill_id)
        rev = int(exec_revision or 0)
        c_status, c_text = self._classify_fill_commission(commission, commission_status)
        out = {"inserted": False, "commission_updated": False, "status": None, "needs_reconciliation": False, "anomaly": None, "reason": ""}
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                order = self._conn.execute("SELECT * FROM orders WHERE order_ref = ?", (order_ref,)).fetchone()
                if order is None:
                    self._conn.execute("COMMIT")
                    out.update(needs_reconciliation=True, anomaly="ORDER_NOT_FOUND", reason="no order row for this execution")
                    return out
                out["status"] = order["status"]
                existing = self._conn.execute(
                    "SELECT * FROM order_fills WHERE fill_id = ? OR (broker_exec_id = ? AND exec_revision = ?)",
                    (fill_id, base, rev),
                ).fetchone()
                if existing is not None:
                    if existing["order_ref"] != order_ref:
                        out.update(needs_reconciliation=True, anomaly="EXEC_ID_REUSED_ACROSS_ORDERS", reason="execution recorded on another order")
                    elif c_status == commission_mod.REPORTED and existing["commission_status"] != commission_mod.REPORTED:
                        cur = self._conn.execute(
                            "UPDATE order_fills SET commission = ?, commission_status = ? WHERE fill_id = ?"
                            " AND (commission_status IS NULL OR commission_status != ?)",
                            (c_text, commission_mod.REPORTED, existing["fill_id"], commission_mod.REPORTED),
                        )
                        out["commission_updated"] = cur.rowcount == 1
                    self._conn.execute("COMMIT")
                    return out
                other_order = self._conn.execute(
                    "SELECT 1 FROM order_fills WHERE broker_exec_id = ? AND order_ref != ? LIMIT 1", (base, order_ref)
                ).fetchone()
                if other_order is not None:
                    out.update(needs_reconciliation=True, anomaly="EXEC_ID_REUSED_ACROSS_ORDERS", reason="execution id base used by another order")
                higher = self._conn.execute(
                    "SELECT 1 FROM order_fills WHERE broker_exec_id = ? AND order_ref = ? AND exec_revision > ? LIMIT 1",
                    (base, order_ref, rev),
                ).fetchone()
                superseded = 1 if higher is not None else 0
                self._conn.execute(
                    """
                    INSERT INTO order_fills (
                        fill_id, order_ref, research_id, symbol, action, filled_qty,
                        fill_price, fill_utc, cumulative_qty, remaining_qty, commission, exchange,
                        broker_exec_id, exec_revision, superseded, commission_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        fill_id,
                        order_ref,
                        order["research_id"],
                        order["symbol"],
                        order["action"],
                        int(filled_qty),
                        px_str,
                        fill_s,
                        c_text,
                        exchange,
                        base,
                        rev,
                        superseded,
                        c_status,
                    ),
                )
                out["inserted"] = True
                if not superseded:
                    self._conn.execute(
                        "UPDATE order_fills SET superseded = 1 WHERE broker_exec_id = ? AND order_ref = ? AND exec_revision < ?",
                        (base, order_ref, rev),
                    )
                fills = self._conn.execute(
                    "SELECT * FROM order_fills WHERE order_ref = ? AND superseded = 0 ORDER BY fill_utc ASC, rowid ASC",
                    (order_ref,),
                ).fetchall()
                quantity = int(order["quantity"])
                cum_qty = 0
                total_cost = Decimal("0")
                first_fill = None
                for fl in fills:
                    q = int(fl["filled_qty"])
                    cum_qty += q
                    total_cost += Decimal(q) * Decimal(str(fl["fill_price"]))
                    if first_fill is None:
                        first_fill = fl["fill_utc"]
                    self._conn.execute(
                        "UPDATE order_fills SET cumulative_qty = ?, remaining_qty = ? WHERE fill_id = ?",
                        (cum_qty, max(0, quantity - cum_qty), fl["fill_id"]),
                    )
                rem_total = max(0, quantity - cum_qty)
                avg_px = str((total_cost / Decimal(cum_qty)).quantize(Decimal("0.0001"))) if cum_qty > 0 else None
                current = order["status"]
                res = order_state.apply_broker_event(
                    current, cum_qty, quantity, order_state.BrokerEvent(order_state.EV_FILL)
                )
                new_status = res.new_status if res.legal else current
                if cum_qty > quantity:
                    out.update(needs_reconciliation=True, anomaly="OVERFILL", reason=f"filled {cum_qty} > order quantity {quantity}")
                elif not res.legal:
                    out.update(needs_reconciliation=True, anomaly="FILL_TRANSITION_REFUSED", reason=res.reason)
                elif res.needs_reconciliation:
                    out.update(needs_reconciliation=True, reason=res.reason)
                    if cum_qty == 0:
                        out["anomaly"] = "ZERO_CUMULATIVE"
                newly_terminal = order_state.is_terminal(new_status) and not order_state.is_terminal(current)
                completed_s = fill_s if newly_terminal else order["completed_utc"]
                messages = _jload(order["messages_json"], [])
                if out["needs_reconciliation"]:
                    messages = [*messages, f"fill {fill_id}: needs reconciliation ({out['reason']})"]
                    logger.warning("order %s fill %s: needs reconciliation (%s)", order_ref, fill_id, out["reason"])
                self._conn.execute(
                    """
                    UPDATE orders
                    SET filled_qty = ?, remaining_qty = ?, avg_fill_price = ?,
                        status = ?, first_fill_utc = COALESCE(first_fill_utc, ?),
                        completed_utc = ?, messages_json = ?,
                        terminal_confirmed_utc = CASE WHEN ? THEN COALESCE(terminal_confirmed_utc, ?) ELSE terminal_confirmed_utc END
                    WHERE order_ref = ?
                    """,
                    (
                        cum_qty,
                        rem_total,
                        avg_px,
                        new_status,
                        first_fill,
                        completed_s,
                        _jdump(messages),
                        1 if newly_terminal else 0,
                        fill_s,
                        order_ref,
                    ),
                )
                self._conn.execute("COMMIT")
                out["status"] = new_status
                return out
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_buy_caps_record(self, *, order_ref: str | None = None, risk_id: str | None = None) -> dict | None:
        """The v5 BUY caps record of an order (joined on orders.risk_id) or of a risk check; None = not recorded (an order
        or check from before v5, a SELL, or a BUY refused before the caps ran). Never a zero in place of a missing value."""
        with self._lock:
            if risk_id is not None:
                row = self._conn.execute("SELECT * FROM buy_cap_records WHERE risk_id = ?", (risk_id,)).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT b.* FROM buy_cap_records b JOIN orders o ON o.risk_id = b.risk_id WHERE o.order_ref = ?", (order_ref,)
                ).fetchone()
        if row is None:
            return None
        out = dict(row)
        out["record"] = json.loads(out.pop("record_json"))
        return out

    def get_order(self, order_ref: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM orders WHERE order_ref = ?", (order_ref,)).fetchone()
            return self._row_to_order(row) if row else None

    def get_risk_check(self, risk_id: str) -> dict | None:
        """One risk_checks row (read only), with its JSON fields decoded."""
        with self._lock:
            row = self._conn.execute("SELECT * FROM risk_checks WHERE risk_id = ?", (risk_id,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["approved"] = bool(d["approved"])
        d["reasons"] = _jload(d.pop("reasons_json"), [])
        d["quote_snapshot"] = _jload(d.pop("quote_snapshot_json"), None)
        d["account_snapshot"] = _jload(d.pop("account_snapshot_json"), None)
        return d

    def list_orders(self, statuses: tuple[str, ...] | None = None, symbol: str | None = None, limit: int = 200) -> list[dict]:
        clauses: list[str] = []
        params: list[object] = []
        if statuses:
            ph = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({ph})")
            params.extend(statuses)
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM orders {where} ORDER BY created_utc DESC LIMIT ?", tuple(params)
            ).fetchall()
            return [self._row_to_order(r) for r in rows]

    def list_fills(self, symbol: str | None = None) -> list[dict]:
        """Execution fills as plain dicts, in no guaranteed order (callers sort by parsed time). Latest execution
        revision only: superseded revisions are left out so no reader double counts a corrected execution."""
        sql = (
            "SELECT fill_id, order_ref, research_id, symbol, action, filled_qty, fill_price, fill_utc, commission, "
            "commission_status FROM order_fills WHERE superseded = 0"
        )
        params: tuple = ()
        if symbol:
            sql += " AND symbol = ?"
            params = (symbol.upper(),)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def list_fills_raw(self, symbol: str | None = None) -> list[dict]:
        """Every order_fills row with every column (broker_exec_id, exec_revision, superseded, commission_status
        included), superseded revisions too, plus its SQLite rowid under the key `rowid` (storage order, the ledger's
        tie-break between two rows of one execution). Unfiltered (no release_guard): for the ledgers and reconciliation only."""
        sql = "SELECT rowid AS rowid, * FROM order_fills"
        params: tuple = ()
        if symbol:
            sql += " WHERE symbol = ?"
            params = (symbol.upper(),)
        with self._lock:
            rows = self._conn.execute(sql + " ORDER BY fill_utc ASC, rowid ASC", params).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------------ reconcile runs, lock, execution coverage (v2)

    def record_reconcile_run(self, row: dict) -> None:
        """Insert one reconcile_runs row (run_id, started/completed utc, lease generation, the three coverage flags,
        execution_watermark_utc, result OK / MISMATCH / INCOMPLETE, details)."""
        result = str(row.get("result") or "")
        if result not in RECONCILE_RESULTS:
            raise ValueError(f"reconcile result must be one of {RECONCILE_RESULTS}, got {result!r}")
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    """
                    INSERT INTO reconcile_runs (
                        run_id, started_utc, completed_utc, lease_generation, open_orders_ok, executions_ok,
                        positions_ok, execution_watermark_utc, result, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(row["run_id"]),
                        _iso(row["started_utc"]),
                        _iso(row.get("completed_utc")),
                        row.get("lease_generation"),
                        1 if row.get("open_orders_ok") else 0,
                        1 if row.get("executions_ok") else 0,
                        1 if row.get("positions_ok") else 0,
                        _iso(row.get("execution_watermark_utc")),
                        result,
                        _jdump(row.get("details") or {}),
                    ),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _reconcile_run_dict(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["details"] = _jload(d.pop("details_json"), {})
        for k in ("open_orders_ok", "executions_ok", "positions_ok"):
            d[k] = bool(d[k])
        d["full_coverage"] = d["open_orders_ok"] and d["executions_ok"] and d["positions_ok"]
        return d

    def list_reconcile_runs(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM reconcile_runs ORDER BY started_utc DESC, rowid DESC LIMIT ?", (int(limit),)
            ).fetchall()
        return [self._reconcile_run_dict(r) for r in rows]

    def get_reconcile_run(self, run_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM reconcile_runs WHERE run_id = ?", (run_id,)).fetchone()
        return self._reconcile_run_dict(row) if row is not None else None

    def incomplete_reconcile_streak(self) -> int:
        """Number of most recent consecutive reconcile runs without full coverage (open orders, executions and
        positions all read), counted from the reconcile_runs table (survives restarts)."""
        streak = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT open_orders_ok, executions_ok, positions_ok FROM reconcile_runs ORDER BY started_utc DESC, rowid DESC LIMIT 1000"
            ).fetchall()
        for r in rows:
            if r["open_orders_ok"] and r["executions_ok"] and r["positions_ok"]:
                break
            streak += 1
        return streak

    def _get_control(self, key: str) -> tuple[bool, object]:
        """(present, decoded value); an undecodable value is returned as the sentinel string '<unreadable>'."""
        with self._lock:
            row = self._conn.execute("SELECT value_json FROM desk_control WHERE key = ?", (key,)).fetchone()
        if row is None:
            return False, None
        try:
            return True, json.loads(row["value_json"])
        except (TypeError, ValueError):
            return True, "<unreadable>"

    def _put_control_tx(self, key: str, value: dict, now_s: str) -> None:
        self._conn.execute(
            "INSERT INTO desk_control (key, value_json, updated_utc) VALUES (?, ?, ?)"
            " ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_utc = excluded.updated_utc",
            (key, _jdump(value), now_s),
        )

    def get_desk_run(self) -> dict | str | None:
        """The DESK_RUN record (practice.new_run), None when this database has none; '<unreadable>' when it is damaged."""
        return self._get_control(practice.RUN_KEY)[1]

    def put_desk_run(self, run: dict) -> None:
        practice.account_of(run)  # refuses an unusable record
        with self._lock:
            self._put_control_tx(practice.RUN_KEY, run, run["started_utc"])

    def get_reconciliation_lock(self) -> dict | None:
        """The RECONCILIATION_REQUIRED lock, or None when it is not set. Fail closed: a stored value that is not a
        JSON object with "active": false is treated as set."""
        present, val = self._get_control(RECONCILIATION_LOCK_KEY)
        if not present:
            return None
        if not isinstance(val, dict):
            return {"active": True, "reasons": ["UNREADABLE_LOCK_VALUE"]}
        if val.get("active") is False:
            return None
        return {**val, "active": True}

    def reconciliation_required(self) -> bool:
        """True while the lock is set; also True when it cannot be read (fail closed)."""
        try:
            return self.get_reconciliation_lock() is not None
        except Exception:
            logger.exception("reconciliation lock unreadable: treated as set")
            return True

    def set_reconciliation_lock(self, *, reasons: list[str], run_id: str | None, now_utc: dt.datetime | str, details=None) -> dict:
        """Set (or keep) RECONCILIATION_REQUIRED. The first set time is kept while it stays set."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT value_json FROM desk_control WHERE key = ?", (RECONCILIATION_LOCK_KEY,)).fetchone()
                old = _jload(row["value_json"], None) if row is not None else None
                since = old.get("since_utc") if isinstance(old, dict) and old.get("active") is not False else None
                value = {
                    "active": True,
                    "since_utc": since or now_s,
                    "updated_utc": now_s,
                    "run_id": run_id,
                    "reasons": [str(r) for r in reasons],
                    "details": details,
                }
                self._put_control_tx(RECONCILIATION_LOCK_KEY, value, now_s)
                self._conn.execute("COMMIT")
                return value
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def clear_reconciliation_lock(self, *, run_id: str, now_utc: dt.datetime | str) -> bool:
        """Clear RECONCILIATION_REQUIRED, only on the evidence of a recorded reconcile run: `run_id` must be the latest
        reconcile_runs row, completed, with result OK and full coverage. Anything else is refused (returns False).
        Nothing else (restart, restore, migration) ever clears the lock."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                latest = self._conn.execute("SELECT * FROM reconcile_runs ORDER BY started_utc DESC, rowid DESC LIMIT 1").fetchone()
                ok = (
                    latest is not None
                    and latest["run_id"] == run_id
                    and latest["result"] == "OK"
                    and latest["completed_utc"]
                    and latest["open_orders_ok"]
                    and latest["executions_ok"]
                    and latest["positions_ok"]
                )
                if not ok:
                    self._conn.execute("COMMIT")
                    logger.warning("reconciliation lock NOT cleared: run %s is not the latest OK full-coverage run", run_id)
                    return False
                row = self._conn.execute("SELECT value_json FROM desk_control WHERE key = ?", (RECONCILIATION_LOCK_KEY,)).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return True
                old = _jload(row["value_json"], None)
                value = {"active": False, "cleared_utc": now_s, "cleared_by_run_id": run_id, "previous": old}
                self._put_control_tx(RECONCILIATION_LOCK_KEY, value, now_s)
                self._conn.execute("COMMIT")
                return True
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def note_cancel_resent(self, order_ref: str, *, previous_utc: str | None, now_utc: dt.datetime | str, message: str) -> bool:
        """Record a re-sent desk cancel: cancel_requested_utc moves to now_utc and a message is appended, only while the
        row is still CANCEL_REQUESTED with the cancel_requested_utc the caller read (compare-and-set). No status change.
        Returns False when nothing was written (the caller then sends nothing)."""
        now_s = _iso(now_utc) or ""
        if not previous_utc or not now_s:
            return False
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute(
                    "SELECT messages_json FROM orders WHERE order_ref = ? AND status = ? AND cancel_requested_utc = ?",
                    (order_ref, order_state.CANCEL_REQUESTED, previous_utc),
                ).fetchone()
                if row is None:
                    self._conn.execute("COMMIT")
                    return False
                messages = [*_jload(row["messages_json"], []), str(message)]
                cur = self._conn.execute(
                    "UPDATE orders SET cancel_requested_utc = ?, messages_json = ? WHERE order_ref = ? AND status = ? AND cancel_requested_utc = ?",
                    (now_s, _jdump(messages), order_ref, order_state.CANCEL_REQUESTED, previous_utc),
                )
                self._conn.execute("COMMIT")
                return cur.rowcount == 1
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def get_execution_coverage(self) -> dict | None:
        """{"since_utc", "watermark_utc", "run_id"}: executions were read completely and continuously from since_utc
        up to watermark_utc. None when never recorded or unreadable (no coverage claimed)."""
        present, val = self._get_control(EXECUTION_COVERAGE_KEY)
        if not present or not isinstance(val, dict) or not val.get("since_utc") or not val.get("watermark_utc"):
            return None
        return val

    def advance_execution_coverage(
        self, *, run_id: str, reach_start_utc: dt.datetime, read_utc: dt.datetime, now_utc: dt.datetime | str
    ) -> dict:
        """Record a run whose execution read was complete for [reach_start_utc, read_utc]. The watermark only moves
        forward; since_utc is kept while the new read overlaps the previous watermark (continuous coverage), otherwise
        it restarts at reach_start_utc."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._conn.execute("SELECT value_json FROM desk_control WHERE key = ?", (EXECUTION_COVERAGE_KEY,)).fetchone()
                prev = _jload(row["value_json"], None) if row is not None else None
                since, watermark = reach_start_utc, read_utc
                if isinstance(prev, dict) and prev.get("since_utc") and prev.get("watermark_utc"):
                    try:
                        prev_since = settings.parse_utc(prev["since_utc"])
                        prev_wm = settings.parse_utc(prev["watermark_utc"])
                    except (TypeError, ValueError):
                        prev_since = prev_wm = None
                    if prev_wm is not None:
                        if prev_wm >= reach_start_utc:
                            since = min(prev_since, reach_start_utc)
                        watermark = max(prev_wm, read_utc)
                value = {"since_utc": _iso(since), "watermark_utc": _iso(watermark), "run_id": run_id}
                self._put_control_tx(EXECUTION_COVERAGE_KEY, value, now_s)
                self._conn.execute("COMMIT")
                return value
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def _row_to_order(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["messages"] = _jload(d.pop("messages_json"), [])
        d["is_replay"] = bool(d["is_replay"])
        return d

    def list_open_or_reconcile_orders(self) -> list[dict]:
        return self.list_orders(statuses=ACTIVE_ORDER_STATUSES, limit=500)

    def active_reserved_notional(self) -> Decimal:
        placeholders = ",".join("?" for _ in ACTIVE_ORDER_STATUSES)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT action, quantity, remaining_qty, reserved_notional FROM orders WHERE status IN ({placeholders})",
                ACTIVE_ORDER_STATUSES,
            ).fetchall()
        total = Decimal("0")
        for r in rows:
            if r["action"] == "BUY" and r["quantity"] > 0:
                ratio = Decimal(r["remaining_qty"]) / Decimal(r["quantity"])
                total += Decimal(str(r["reserved_notional"] or "0")) * ratio
        return total.quantize(Decimal("0.01"))

    # ------------------------------------------------------------------ intraday bars & market data status

    @_rollback_on_error
    def upsert_intraday_bars(
        self, symbol: str, bars: list[dict], source: str, delayed: bool, updated_utc: dt.datetime
    ) -> None:
        upd_s = _iso(updated_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            for b in bars:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO intraday_bars (
                        symbol, bar_utc, open, high, low, close, volume, source, delayed, updated_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        symbol.upper(),
                        _iso(b["bar_utc"]),
                        str(b["open"]),
                        str(b["high"]),
                        str(b["low"]),
                        str(b["close"]),
                        str(b["volume"]),
                        source,
                        1 if delayed else 0,
                        upd_s,
                    ),
                )
            self._conn.execute("COMMIT")

    def get_intraday_bars(self, symbol: str, as_of_utc: dt.datetime | None = None, limit: int = 240) -> list[dict]:
        with self._lock:
            if as_of_utc is not None:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM intraday_bars WHERE symbol = ? AND bar_utc <= ?
                        ORDER BY bar_utc DESC LIMIT ?
                    ) ORDER BY bar_utc ASC
                    """,
                    (symbol.upper(), _iso(as_of_utc), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM intraday_bars WHERE symbol = ?
                        ORDER BY bar_utc DESC LIMIT ?
                    ) ORDER BY bar_utc ASC
                    """,
                    (symbol.upper(), limit),
                ).fetchall()
        return [
            {
                "bar_utc": r["bar_utc"],
                "open": r["open"],
                "high": r["high"],
                "low": r["low"],
                "close": r["close"],
                "volume": r["volume"],
                "source": r["source"],
                "delayed": bool(r["delayed"]),
                "updated_utc": r["updated_utc"],
            }
            for r in rows
        ]

    @_rollback_on_error
    def upsert_mtf_bars(
        self, symbol: str, timeframe: str, bars: list[dict], source: str, delayed: bool, updated_utc: dt.datetime
    ) -> None:
        upd_s = _iso(updated_utc) or ""
        sym = symbol.upper()
        tf = timeframe.lower()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            for b in bars:
                self._conn.execute(
                    """
                    INSERT OR REPLACE INTO mtf_bars (
                        symbol, timeframe, bar_utc, open, high, low, close, volume, source, delayed, updated_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sym,
                        tf,
                        _iso(b["bar_utc"]),
                        str(b["open"]),
                        str(b["high"]),
                        str(b["low"]),
                        str(b["close"]),
                        str(b["volume"]),
                        source,
                        1 if delayed else 0,
                        upd_s,
                    ),
                )
            self._conn.execute("COMMIT")

    def get_mtf_bars(
        self, symbol: str, timeframe: str, as_of_utc: dt.datetime | None = None, limit: int = 160
    ) -> list[dict]:
        sym = symbol.upper()
        tf = timeframe.lower()
        with self._lock:
            if as_of_utc is not None:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM mtf_bars WHERE symbol = ? AND timeframe = ? AND bar_utc <= ?
                        ORDER BY bar_utc DESC LIMIT ?
                    ) ORDER BY bar_utc ASC
                    """,
                    (sym, tf, _iso(as_of_utc), limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM mtf_bars WHERE symbol = ? AND timeframe = ?
                        ORDER BY bar_utc DESC LIMIT ?
                    ) ORDER BY bar_utc ASC
                    """,
                    (sym, tf, limit),
                ).fetchall()
        return [
            {
                "bar_utc": r["bar_utc"],
                "open": r["open"],
                "high": r["high"],
                "low": r["low"],
                "close": r["close"],
                "volume": r["volume"],
                "source": r["source"],
                "delayed": bool(r["delayed"]),
                "updated_utc": r["updated_utc"],
            }
            for r in rows
        ]

    @_rollback_on_error
    def set_market_data_status(
        self,
        symbol: str,
        timeframe: str,
        available: bool,
        delayed: bool,
        source: str,
        reason: str,
        updated_utc: dt.datetime,
    ) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                INSERT OR REPLACE INTO market_data_status (
                    symbol, timeframe, available, delayed, source, reason, updated_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (symbol.upper(), timeframe, 1 if available else 0, 1 if delayed else 0, source, reason, _iso(updated_utc)),
            )
            self._conn.execute("COMMIT")

    def get_market_data_status(self, symbol: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM market_data_status WHERE symbol = ?", (symbol.upper(),)).fetchone()
            if row is None:
                return None
            d = dict(row)
            d["available"] = bool(d["available"])
            d["delayed"] = bool(d["delayed"])
            return d

    # ------------------------------------------------------------------ AI K-line watches

    def upsert_kline_watch(
        self,
        *,
        symbol: str,
        timeframe: str,
        condition: str,
        target_price: str | None = None,
        target_pct: str | None = None,
        min_vol_ratio: str = "0",
        note: str = "",
        ttl_hours: int = 6,
        created_utc: dt.datetime,
        expires_utc: dt.datetime,
        source_research_id: str | None = None,
        max_active: int | None = None,
    ) -> dict:
        sym = release_guard.assert_allowed(symbol, context="store.upsert_kline_watch")
        tf = str(timeframe).strip().lower()
        cond = str(condition).strip().upper()
        c_iso = _iso(created_utc) or ""
        e_iso = _iso(expires_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    """
                    SELECT watch_id FROM kline_watches
                    WHERE symbol = ? AND timeframe = ? AND condition = ? AND status = 'ACTIVE'
                    """,
                    (sym, tf, cond),
                ).fetchone()
                if existing:
                    wid = existing["watch_id"]
                    self._conn.execute(
                        """
                        UPDATE kline_watches
                        SET target_price = ?, target_pct = ?, min_vol_ratio = ?, note = ?,
                            updated_utc = ?, expires_utc = ?, source_research_id = COALESCE(?, source_research_id)
                        WHERE watch_id = ?
                        """,
                        (target_price, target_pct, str(min_vol_ratio), note[:240], c_iso, e_iso, source_research_id, wid),
                    )
                else:
                    if max_active is None:  # callers pass watches.max_active_watches(cfg); lazy import avoids a cycle
                        from event_desk.watches import DEFAULT_MAX_ACTIVE_WATCHES as max_active
                    cnt = self._conn.execute("SELECT COUNT(*) AS c FROM kline_watches WHERE status = 'ACTIVE'").fetchone()["c"]
                    if cnt >= max_active:
                        raise ValueError(
                            f"maximum active kline watches reached ({max_active}); "
                            "list_kline_watches and cancel_kline_watch one to free a slot"
                        )
                    wid = new_id("kw")
                    self._conn.execute(
                        """
                        INSERT INTO kline_watches (
                            watch_id, symbol, timeframe, condition, target_price, target_pct,
                            min_vol_ratio, note, status, source_research_id, created_utc, updated_utc, expires_utc
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?)
                        """,
                        (
                            wid,
                            sym,
                            tf,
                            cond,
                            target_price,
                            target_pct,
                            str(min_vol_ratio),
                            note[:240],
                            source_research_id,
                            c_iso,
                            c_iso,
                            e_iso,
                        ),
                    )
                row = dict(self._conn.execute("SELECT * FROM kline_watches WHERE watch_id = ?", (wid,)).fetchone())
                self._conn.execute("COMMIT")
                return row
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def list_kline_watches(
        self,
        *,
        status: str | None = None,
        symbol: str | None = None,
        limit: int = 50,
        active_at_utc: dt.datetime | None = None,
    ) -> list[dict]:
        """Watches, newest first. active_at_utc (replay): only watches that were ACTIVE then and are unchanged since
        (created, last updated and not expired by then), so no later note, target, trigger or status is shown."""
        clauses: list[str] = []
        params: list[object] = []
        if active_at_utc is not None:
            at_s = _iso(active_at_utc) or ""
            clauses.append("status = 'ACTIVE' AND created_utc <= ? AND updated_utc <= ? AND expires_utc > ?")
            params.extend([at_s, at_s, at_s])
        if status:
            clauses.append("status = ?")
            params.append(status.upper())
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM kline_watches {where} ORDER BY created_utc DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
            return [dict(r) for r in rows if not release_guard.is_excluded(str(r["symbol"]))]

    @_rollback_on_error
    def cancel_kline_watch(self, watch_id: str, *, now_utc: dt.datetime | None = None) -> bool:
        now_s = _iso(now_utc or settings.utcnow()) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute(
                "UPDATE kline_watches SET status = 'CANCELLED', updated_utc = ? WHERE watch_id = ? AND status = 'ACTIVE'",
                (now_s, watch_id),
            )
            self._conn.execute("COMMIT")
            return cur.rowcount > 0

    @_rollback_on_error
    def expire_kline_watches(self, now_utc: dt.datetime) -> int:
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            cur = self._conn.execute(
                "UPDATE kline_watches SET status = 'EXPIRED', updated_utc = ? WHERE status = 'ACTIVE' AND expires_utc <= ?",
                (now_s, now_s),
            )
            self._conn.execute("COMMIT")
            return cur.rowcount

    def trigger_kline_watch(
        self,
        *,
        watch_id: str,
        trigger_price: str,
        bar_utc: str,
        detail: str,
        now_utc: dt.datetime,
        market_session: str,
    ) -> tuple[bool, str | None]:
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                w = self._conn.execute(
                    "SELECT * FROM kline_watches WHERE watch_id = ? AND status = 'ACTIVE'",
                    (watch_id,),
                ).fetchone()
                if w is None:
                    self._conn.execute("COMMIT")
                    return False, None
                sym = str(w["symbol"]).upper()
                if release_guard.is_excluded(sym):
                    self._conn.execute("COMMIT")
                    return False, None
                ev_id = f"ev_watch_{watch_id}"
                dedupe = f"watch:{watch_id}"
                note = str(w["note"] or "").strip()
                tgt_txt = w["target_price"] or (f"{w['target_pct']}%" if w["target_pct"] else "")
                headline = f"[K線追蹤觸發 {sym} {w['timeframe']} {w['condition']}{' ' + tgt_txt if tgt_txt else ''}] {detail}"
                if note:
                    headline = f"{headline} — {note}"
                payload = {
                    "watch_id": watch_id,
                    "symbol": sym,
                    "timeframe": w["timeframe"],
                    "condition": w["condition"],
                    "target_price": w["target_price"],
                    "target_pct": w["target_pct"],
                    "min_vol_ratio": w["min_vol_ratio"],
                    "note": note,
                    "source_research_id": w["source_research_id"],
                    "trigger_price": trigger_price,
                    "bar_utc": bar_utc,
                    "detail": detail,
                }
                self._conn.execute(
                    """
                    UPDATE kline_watches
                    SET status = 'TRIGGERED', updated_utc = ?, triggered_utc = ?, trigger_price = ?, trigger_event_id = ?
                    WHERE watch_id = ? AND status = 'ACTIVE'
                    """,
                    (now_s, now_s, str(trigger_price), ev_id, watch_id),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO events (
                        event_id, event_type, source, dedupe_key, published_utc, received_utc,
                        market_session, symbols_json, headline, payload_json, status,
                        deferred_until_utc, replay_mode, created_utc, updated_utc
                    ) VALUES (?, 'KLINE_WATCH', 'ai_kline_tracker', ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, 0, ?, ?)
                    """,
                    (
                        ev_id,
                        dedupe,
                        bar_utc or now_s,
                        now_s,
                        market_session,
                        _jdump([sym]),
                        headline[:300],
                        _jdump(payload),
                        now_s,
                        now_s,
                    ),
                )
                self._conn.execute("COMMIT")
                return True, ev_id
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # ------------------------------------------------------------------ query APIs for frontend / HTTP

    def list_decisions(
        self,
        *,
        date: str | None = None,
        symbol: str | None = None,
        trigger_type: str | None = None,
        trigger_source: str | None = None,
        outcome: str | None = None,
        limit: int = 100,
        tz: dt.tzinfo | None = None,
    ) -> list[dict]:
        """Research runs, newest first. `date` is one calendar day in `tz` (default UTC)."""
        where, params = "", []
        if date:
            try:
                day = dt.datetime.combine(dt.date.fromisoformat(date), dt.time(), tz or dt.timezone.utc)
            except ValueError:
                return []
            where, params = "WHERE started_utc >= ? AND started_utc < ?", [_iso(day), _iso(day + dt.timedelta(days=1))]
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM research_runs {where} ORDER BY started_utc DESC LIMIT ?", (*params, max(limit * 4, 200))
            ).fetchall()
            out: list[dict] = []
            for r in rows:
                decs = _jload(r["decisions_json"], [])
                syms = _jload(r["target_symbols_json"], [])
                dec_syms = {str(d.get("symbol") or "").upper() for d in decs}
                all_syms = sorted(set(syms) | dec_syms)
                if symbol and symbol.upper() not in all_syms:
                    continue
                if trigger_type and r["trigger_type"] != trigger_type:
                    continue
                if trigger_source and r["trigger_source"] != trigger_source:
                    continue
                # Determine high-level outcome badge
                actions = [d.get("action") for d in decs]
                if r["status"] in ("RUNNING", "FAILED", "TIMEOUT", "INTERRUPTED", "INSUFFICIENT_DATA", "STALE_DATA"):
                    row_outcome = r["status"]
                elif any(a in ("BUY", "SELL") for a in actions):
                    row_outcome = "/".join(sorted({a for a in actions if a in ("BUY", "SELL")}))
                else:
                    row_outcome = "HOLD"
                if outcome and outcome.upper() != row_outcome and outcome.upper() != r["status"]:
                    continue

                orders = [
                    self._row_to_order(o)
                    for o in self._conn.execute(
                        "SELECT * FROM orders WHERE research_id = ? ORDER BY created_utc ASC", (r["research_id"],)
                    ).fetchall()
                ]
                risks = [
                    dict(rk)
                    for rk in self._conn.execute(
                        """
                        SELECT risk_id, symbol, action, execution_policy, approved, decision_status,
                               reasons_json, planned_qty, ref_price, limit_price
                        FROM risk_checks WHERE research_id = ?
                        """,
                        (r["research_id"],),
                    ).fetchall()
                ]
                for rk in risks:
                    rk["approved"] = bool(rk["approved"])
                    rk["reasons"] = _jload(rk.pop("reasons_json"), [])
                ev_row = self._conn.execute("SELECT headline, market_session FROM events WHERE event_id = ?", (r["event_id"],)).fetchone()
                tc_count = self._conn.execute(
                    "SELECT COUNT(*) AS c FROM tool_calls WHERE research_id = ?", (r["research_id"],)
                ).fetchone()["c"]
                out.append(
                    {
                        "research_id": r["research_id"],
                        "event_id": r["event_id"],
                        "trigger_type": r["trigger_type"],
                        "trigger_source": r["trigger_source"],
                        "headline": ev_row["headline"] if ev_row else "",
                        "market_session": ev_row["market_session"] if ev_row else "",
                        "as_of_utc": r["as_of_utc"],
                        "started_utc": r["started_utc"],
                        "completed_utc": r["completed_utc"],
                        "model": r["model"],
                        "prompt_version": r["prompt_version"],
                        "status": r["status"],
                        "outcome": row_outcome,
                        "target_symbols": syms,
                        "decisions": decs,
                        "market_view": r["market_view"],
                        "no_trade_reason": r["no_trade_reason"],
                        "errors": _jload(r["errors_json"], []),
                        "tool_call_count": tc_count,
                        "risk_checks": risks,
                        "orders": orders,
                        "is_replay": bool(r["is_replay"]),
                        "is_backfill": r["trigger_source"] == BACKFILL_TRIGGER_SOURCE,
                        "latency": _jload(r["latency_json"], {}),
                    }
                )
                if len(out) >= limit:
                    break
            return out

    def get_decision_briefs(self, research_ids: list[str], symbol: str) -> dict[str, dict]:
        """Short decision summary per research id, for the symbol's entry in decisions_json. Read-only.

        Ids with no research_runs row are absent from the result."""
        out: dict[str, dict] = {}
        sym = symbol.upper()
        for rid in dict.fromkeys(i for i in research_ids if i):
            with self._lock:
                row = self._conn.execute(
                    "SELECT research_id, trigger_type, started_utc, decisions_json FROM research_runs "
                    "WHERE research_id = ?",
                    (rid,),
                ).fetchone()
            if row is None:
                continue
            decisions = _jload(row["decisions_json"], [])
            match = next(
                (d for d in decisions if isinstance(d, dict) and str(d.get("symbol") or "").upper() == sym), None
            )
            rationale = match.get("rationale") if match else None
            out[rid] = {
                "research_id": row["research_id"],
                "trigger_type": row["trigger_type"],
                "started_utc": row["started_utc"],
                "action": match.get("action") if match else None,
                "size_pct": match.get("size_pct") if match else None,
                "rationale": str(rationale)[:140] if rationale is not None else None,
            }
        return out

    def get_research_detail(self, research_id: str) -> dict | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM research_runs WHERE research_id = ?", (research_id,)).fetchone()
            if r is None:
                return None
            ev = self._row_to_event(
                self._conn.execute("SELECT * FROM events WHERE event_id = ?", (r["event_id"],)).fetchone()
            )
            tcs = []
            for tc in self._conn.execute(
                "SELECT * FROM tool_calls WHERE research_id = ? ORDER BY step ASC, id ASC", (research_id,)
            ).fetchall():
                d = dict(tc)
                d["args"] = _jload(d.pop("args_json"), {})
                d["result_snapshot"] = _jload(d.pop("result_snapshot_json"), None)
                tcs.append(d)
            risks = []
            for rk in self._conn.execute(
                "SELECT * FROM risk_checks WHERE research_id = ? ORDER BY checked_utc ASC", (research_id,)
            ).fetchall():
                d = dict(rk)
                d["approved"] = bool(d["approved"])
                d["reasons"] = _jload(d.pop("reasons_json"), [])
                d["quote_snapshot"] = _jload(d.pop("quote_snapshot_json"), None)
                d["account_snapshot"] = _jload(d.pop("account_snapshot_json"), None)
                risks.append(d)
            orders = []
            for o in self._conn.execute(
                "SELECT * FROM orders WHERE research_id = ? ORDER BY created_utc ASC", (research_id,)
            ).fetchall():
                od = self._row_to_order(o)
                fills = [
                    dict(fl)
                    for fl in self._conn.execute(
                        "SELECT * FROM order_fills WHERE order_ref = ? AND superseded = 0 ORDER BY fill_utc ASC, rowid ASC",
                        (od["order_ref"],),
                    ).fetchall()
                ]
                od["fills"] = fills
                orders.append(od)
            return {
                "research_id": r["research_id"],
                "event_id": r["event_id"],
                "event": ev,
                "trigger_type": r["trigger_type"],
                "trigger_source": r["trigger_source"],
                "as_of_utc": r["as_of_utc"],
                "started_utc": r["started_utc"],
                "completed_utc": r["completed_utc"],
                "provider": r["provider"],
                "model": r["model"],
                "prompt_version": r["prompt_version"],
                "status": r["status"],
                "market_view": r["market_view"],
                "no_trade_reason": r["no_trade_reason"],
                "target_symbols": _jload(r["target_symbols_json"], []),
                "decisions": _jload(r["decisions_json"], []),
                "errors": _jload(r["errors_json"], []),
                "trigger_snapshot": _jload(r["trigger_snapshot_json"], {}),
                "holdings_snapshot": _jload(r["holdings_snapshot_json"], {}),
                "is_replay": bool(r["is_replay"]),
                "is_backfill": r["trigger_source"] == BACKFILL_TRIGGER_SOURCE,
                "parent_research_id": r["parent_research_id"],
                "latency": _jload(r["latency_json"], {}),
                "tool_calls": tcs,
                "risk_checks": risks,
                "orders": orders,
            }

    def get_chart_markers(self, symbol: str) -> list[dict]:
        sym = symbol.upper()
        markers: list[dict] = []
        with self._lock:
            # 1. News arrivals associated with symbol
            news_rows = self._conn.execute("SELECT * FROM news_items ORDER BY received_utc ASC").fetchall()
            ev_by_news = {
                r["dedupe_key"].removeprefix("news:"): r["event_id"]
                for r in self._conn.execute("SELECT event_id, dedupe_key FROM events WHERE event_type = 'NEWS'").fetchall()
            }
            res_by_ev: dict[str, str] = {}
            for rr in self._conn.execute("SELECT research_id, event_id FROM research_runs ORDER BY started_utc ASC").fetchall():
                res_by_ev.setdefault(rr["event_id"], rr["research_id"])
            for n in news_rows:
                mapped = _jload(n["mapped_etfs_json"], [])
                if sym in mapped:
                    ev_id = ev_by_news.get(n["news_id"])
                    markers.append(
                        {
                            "kind": "NEWS_ARRIVAL",
                            "symbol": sym,
                            "time_utc": n["received_utc"],
                            "published_utc": n["published_utc"],
                            "label": f"新聞: {n['title'][:60]}",
                            "source": n["source"],
                            "event_id": ev_id,
                            "research_id": res_by_ev.get(ev_id or ""),
                            "decision_ref_price": None,
                            "fill_price": None,
                        }
                    )
            # 2. K-line alerts
            for ka in self._conn.execute(
                "SELECT * FROM kline_alerts WHERE symbol = ? ORDER BY bar_date ASC", (sym,)
            ).fetchall():
                markers.append(
                    {
                        "kind": "KLINE_ALERT",
                        "symbol": sym,
                        "time_utc": ka["detected_utc"],
                        "bar_date": ka["bar_date"],
                        "label": f"形態: {ka['code']} ({ka['bias']})",
                        "detail": ka["detail"],
                        "event_id": ka["event_id"],
                        "research_id": res_by_ev.get(ka["event_id"]),
                        "decision_ref_price": ka["close_price"],
                        "fill_price": None,
                    }
                )
            # 3. AI decisions targeting symbol
            for rr in self._conn.execute("SELECT * FROM research_runs ORDER BY started_utc ASC").fetchall():
                decs = _jload(rr["decisions_json"], [])
                syms = _jload(rr["target_symbols_json"], [])
                matched = [d for d in decs if str(d.get("symbol") or "").upper() == sym]
                if not matched and sym not in syms:
                    continue
                t_utc = rr["completed_utc"] or rr["started_utc"]
                # a downtime backfill run is a simulation at a past moment, never a live decision (ruling R30 I3)
                is_bf = rr["trigger_source"] == BACKFILL_TRIGGER_SOURCE
                if matched:
                    d0 = matched[0]
                    act = d0.get("action", "HOLD")
                    rk = self._conn.execute(
                        "SELECT ref_price, limit_price FROM risk_checks WHERE research_id = ? AND symbol = ? LIMIT 1",
                        (rr["research_id"], sym),
                    ).fetchone()
                    markers.append(
                        {
                            "kind": "AI_DECISION",
                            "symbol": sym,
                            "time_utc": t_utc,
                            "action": act,
                            "status": rr["status"],
                            "is_backfill": is_bf,
                            "label": f"{BACKFILL_MARKER_LABEL} · {act} ({rr['status']})" if is_bf else f"AI {act} ({rr['status']})",
                            "rationale": d0.get("rationale"),
                            "event_id": rr["event_id"],
                            "research_id": rr["research_id"],
                            "decision_ref_price": rk["ref_price"] if rk else None,
                            "limit_price": rk["limit_price"] if rk else None,
                            "fill_price": None,
                        }
                    )
                else:
                    markers.append(
                        {
                            "kind": "AI_DECISION",
                            "symbol": sym,
                            "time_utc": t_utc,
                            "action": "HOLD",
                            "status": rr["status"],
                            "is_backfill": is_bf,
                            "label": f"{BACKFILL_MARKER_LABEL} · {rr['status']} (無下單)" if is_bf else f"AI {rr['status']} (無下單)",
                            "rationale": rr["no_trade_reason"] or rr["market_view"],
                            "event_id": rr["event_id"],
                            "research_id": rr["research_id"],
                            "decision_ref_price": None,
                            "limit_price": None,
                            "fill_price": None,
                        }
                    )
            # 4. Orders submitted
            for o in self._conn.execute(
                "SELECT * FROM orders WHERE symbol = ? ORDER BY created_utc ASC", (sym,)
            ).fetchall():
                markers.append(
                    {
                        "kind": "ORDER_SUBMITTED",
                        "symbol": sym,
                        "time_utc": o["sent_utc"] or o["created_utc"],
                        "action": o["action"],
                        "quantity": o["quantity"],
                        "order_type": f"{o['order_type']}/{o['tif']}",
                        "status": o["status"],
                        "label": f"送單 {o['action']} {o['quantity']} ({o['order_type']}/{o['tif']}) [{o['status']}]",
                        "order_ref": o["order_ref"],
                        "event_id": o["event_id"],
                        "research_id": o["research_id"],
                        "decision_ref_price": o["decision_ref_price"],
                        "limit_price": o["limit_price"],
                        "fill_price": o["avg_fill_price"],
                    }
                )
            # 5. Fills (partial and full kept distinct)
            for fl in self._conn.execute(
                "SELECT * FROM order_fills WHERE symbol = ? AND superseded = 0 ORDER BY fill_utc ASC, rowid ASC", (sym,)
            ).fetchall():
                parent = self._conn.execute(
                    "SELECT decision_ref_price, limit_price, event_id FROM orders WHERE order_ref = ?",
                    (fl["order_ref"],),
                ).fetchone()
                is_partial = int(fl["remaining_qty"]) > 0
                markers.append(
                    {
                        "kind": "FILL_PARTIAL" if is_partial else "FILL_FULL",
                        "symbol": sym,
                        "time_utc": fl["fill_utc"],
                        "action": fl["action"],
                        "filled_qty": fl["filled_qty"],
                        "cumulative_qty": fl["cumulative_qty"],
                        "remaining_qty": fl["remaining_qty"],
                        "label": f"{'部分成交' if is_partial else '完全成交'} {fl['action']} {fl['filled_qty']} @ {fl['fill_price']}",
                        "fill_id": fl["fill_id"],
                        "order_ref": fl["order_ref"],
                        "event_id": parent["event_id"] if parent else None,
                        "research_id": fl["research_id"],
                        "decision_ref_price": parent["decision_ref_price"] if parent else None,
                        "limit_price": parent["limit_price"] if parent else None,
                        "fill_price": fl["fill_price"],
                    }
                )
            # 6. MTF 20MA resonance setups
            for ev in self._conn.execute(
                "SELECT * FROM events WHERE event_type = 'MTF_SETUP' ORDER BY received_utc ASC"
            ).fetchall():
                syms = _jload(ev["symbols_json"], [])
                if sym in syms:
                    markers.append(
                        {
                            "kind": "MTF_SETUP",
                            "symbol": sym,
                            "time_utc": ev["received_utc"],
                            "label": ev["headline"],
                            "event_id": ev["event_id"],
                            "research_id": res_by_ev.get(ev["event_id"]),
                            "decision_ref_price": None,
                            "limit_price": None,
                            "fill_price": None,
                        }
                    )
        markers.sort(key=lambda m: str(m.get("time_utc") or ""))
        return markers

    # ------------------------------------------------------------------ schema v3: position epochs, lots, exit incidents

    def _ensure_v3_schema(self) -> None:
        """v3 tables (additive): position_epochs and position_exit_incidents. Inside the migration transaction."""
        self._conn.execute(_POSITION_EPOCHS_DDL)
        self._conn.execute(_EXIT_INCIDENTS_DDL)
        # one open incident per (symbol, epoch); a successor after a RESOLVED one is allowed
        self._conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_exit_incidents_open ON position_exit_incidents(symbol, COALESCE(epoch_id, ''))"
            " WHERE state != 'RESOLVED'"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_exit_incidents_symbol ON position_exit_incidents(symbol, opened_utc)")

    def _backfill_epochs_from_fills(self) -> int:
        """Epochs derived from counted desk fills only (schema v3 migration); INSERT OR IGNORE, so a second process
        opening the same database at the same time changes nothing. No incident is created here."""
        raw = [dict(r) for r in self._conn.execute("SELECT rowid AS rowid, * FROM order_fills ORDER BY fill_utc ASC, rowid ASC")]
        counted, _excl = ledger.latest_revisions(raw)
        derived = positions.derive_epochs(counted)
        n = 0
        for rows in derived["epochs"].values():
            for e in rows:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO position_epochs (symbol, n, epoch_id, opened_utc, closed_utc, source) VALUES (?, ?, ?, ?, ?, ?)",
                    (e["symbol"], int(e["n"]), e["epoch_id"], e["opened_utc"], e["closed_utc"], e["source"]),
                )
                n += cur.rowcount
        if n:
            logger.warning("schema v3: %d position epoch(s) derived from counted desk fills", n)
        return n

    # --- counted fills and lots

    def counted_fills(self, as_of_utc: dt.datetime | None = None) -> list[dict]:
        """Counted desk executions (ledger.latest_revisions over every order_fills row; simulated rows never count).
        With as_of_utc only fills at or before it (an unreadable fill time is left out)."""
        counted, _excl = ledger.latest_revisions(self.list_fills_raw())
        if as_of_utc is None:
            return counted
        out = []
        for f in counted:
            try:
                if settings.parse_utc(f["fill_utc"]) <= as_of_utc:
                    out.append(f)
            except (KeyError, TypeError, ValueError):
                continue
        return out

    def position_lots(self, as_of_utc: dt.datetime | None = None) -> dict:
        """FIFO lots (positions.build_lots) from counted fills, their order rows and the entry decisions; derived on
        every call, never hand-entered. A derived view for epochs, the exit incident engine and display; exit
        parameters (exits.entry_params) never use them."""
        counted = self.counted_fills(as_of_utc)
        orders_by_ref: dict[str, dict] = {}
        for ref in {str(f.get("order_ref") or "") for f in counted}:
            o = self.get_order(ref) if ref else None
            if o is not None:
                orders_by_ref[ref] = o
        return positions.build_lots(counted, orders_by_ref, _LazyDecisions(self))

    # --- epochs

    def list_position_epochs(self, symbol: str | None = None) -> list[dict]:
        sql = "SELECT symbol, n, epoch_id, opened_utc, closed_utc, source FROM position_epochs"
        params: tuple = ()
        if symbol:
            sql += " WHERE symbol = ?"
            params = (symbol.upper(),)
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql + " ORDER BY symbol ASC, n ASC", params).fetchall()]

    def current_epoch(self, symbol: str) -> dict | None:
        """The open epoch of `symbol` (closed_utc NULL, highest n), or None when it is flat."""
        rows = [r for r in self.list_position_epochs(symbol) if not r.get("closed_utc")]
        return max(rows, key=lambda r: int(r["n"])) if rows else None

    def current_epoch_token(self, symbol: str) -> str:
        """positions.epoch_token over the stored epochs: "ep:{SYM}:{n}" when open, else "flat:{SYM}:{last n}"."""
        return positions.epoch_token(symbol, self.list_position_epochs(symbol))

    @staticmethod
    def _last_epoch_change(rows: list[dict]) -> dt.datetime | None:
        times = []
        for r in rows:
            for k in ("opened_utc", "closed_utc"):
                if r.get(k):
                    try:
                        times.append(settings.parse_utc(r[k]))
                    except (TypeError, ValueError):
                        continue
        return max(times) if times else None

    def _next_epoch_n_tx(self, sym: str) -> int:
        row = self._conn.execute("SELECT MAX(n) AS m FROM position_epochs WHERE symbol = ?", (sym,)).fetchone()
        return int(row["m"] or 0) + 1

    @_rollback_on_error
    def sync_epochs_from_fills(self, now_utc: dt.datetime | None = None) -> dict:
        """Apply the flat->held transitions of counted desk fills that are newer than the symbol's last stored epoch
        change (new epoch n = last stored n + 1, source desk_fills). Older transitions were already applied, or overtaken
        by a snapshot change (e.g. a manual close in TWS). At runtime an epoch is CLOSED only by a fresh CONNECTED
        snapshot (sync_epochs_from_snapshot): desk fills netting to zero while the broker still holds shares (a manual
        top-up) must not close it, lift the BUY block or orphan its incident. The v3 migration backfill uses both."""
        derived = positions.derive_epochs(self.counted_fills())
        opened: list[str] = []
        closed: list[str] = []
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            for sym, rows in derived["epochs"].items():
                stored = [
                    dict(r)
                    for r in self._conn.execute(
                        "SELECT symbol, n, epoch_id, opened_utc, closed_utc, source FROM position_epochs WHERE symbol = ?", (sym,)
                    ).fetchall()
                ]
                last = self._last_epoch_change(stored)
                transitions: list[tuple[dt.datetime, int, str]] = []
                for e in rows:
                    transitions.append((settings.parse_utc(e["opened_utc"]), 0, e["opened_utc"]))
                    if e.get("closed_utc"):
                        transitions.append((settings.parse_utc(e["closed_utc"]), 1, e["closed_utc"]))
                for ts, kind, ts_s in sorted(transitions):
                    if last is not None and ts <= last:
                        continue
                    open_row = self._conn.execute(
                        "SELECT n, epoch_id FROM position_epochs WHERE symbol = ? AND closed_utc IS NULL ORDER BY n DESC LIMIT 1", (sym,)
                    ).fetchone()
                    if kind == 0 and open_row is None:
                        n = self._next_epoch_n_tx(sym)
                        eid = positions.epoch_id(sym, n)
                        self._conn.execute(
                            _EPOCH_INSERT_OPEN_SQL,
                            (sym, n, eid, ts_s, positions.SOURCE_DESK_FILLS),
                        )
                        opened.append(eid)
                    last = ts
            self._conn.execute("COMMIT")
        return {"opened": opened, "closed": closed}

    @_rollback_on_error
    def sync_epochs_from_snapshot(self, snap: dict | None, now_utc: dt.datetime, *, max_age_seconds: float) -> dict:
        """Open / close epochs from a CONNECTED ibkr_paper snapshot no older than max_age_seconds. A symbol is left
        alone when the snapshot is not newer than its last counted fill or its last stored epoch change (the snapshot may
        not show that change yet). A disconnected, stale or unreadable snapshot changes nothing. A close also needs
        corroboration (flat_basis: two snapshots in a row, or one plus the epoch's desk fills); until then the epoch
        stays open (only the BUY side waits longer)."""
        out: dict = {"opened": [], "closed": [], "skipped": []}
        taken = snapshot_taken_if_fresh(snap, now_utc, max_age_seconds)
        if taken is None:
            return out
        qty = snapshot_stk_quantities(snap)
        if qty is None:
            return out
        last_fill: dict[str, dt.datetime] = {}
        fills = self.counted_fills()
        for f in fills:
            try:
                ts = settings.parse_utc(f["fill_utc"])
            except (KeyError, TypeError, ValueError):
                continue
            sym = str(f.get("symbol") or "").upper()
            if sym not in last_fill or ts > last_fill[sym]:
                last_fill[sym] = ts
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            stored = [dict(r) for r in self._conn.execute(_EPOCH_SELECT_SQL).fetchall()]
            symbols = {r["symbol"] for r in stored} | set(qty)
            eligible: set[str] = set()
            for sym in symbols:
                change = self._last_epoch_change([r for r in stored if r["symbol"] == sym])
                if (sym in last_fill and taken <= last_fill[sym]) or (change is not None and taken <= change):
                    out["skipped"].append(sym)
                    continue
                eligible.add(sym)
            plan = positions.reconcile_epochs_with_snapshot(
                [r for r in stored if r["symbol"] in eligible], {s: q for s, q in qty.items() if s in eligible}, True, taken
            )
            for e in plan["open"]:
                n = self._next_epoch_n_tx(e["symbol"])
                eid = positions.epoch_id(e["symbol"], n)
                self._conn.execute(
                    _EPOCH_INSERT_OPEN_SQL,
                    (e["symbol"], n, eid, e["opened_utc"], positions.SOURCE_BROKER_SNAPSHOT),
                )
                out["opened"].append(eid)
            for c in plan["close"]:
                row = next((r for r in stored if r["epoch_id"] == c["epoch_id"]), None)
                not_before = max(
                    (t for t in (last_fill.get(c["symbol"]), _parse_utc_or_none((row or {}).get("opened_utc"))) if t is not None),
                    default=None,
                )
                basis = self._flat_basis_tx(
                    c["symbol"], snap, now_utc, max_age_seconds=max_age_seconds, not_before=not_before, epoch=row, fills=fills
                )
                if basis is None:
                    out["skipped"].append(c["symbol"])
                    logger.info("epoch %s: flat in one snapshot only; kept open until corroborated", c["epoch_id"])
                    continue
                self._conn.execute(_EPOCH_CLOSE_SQL, (c["closed_utc"], c["epoch_id"]))
                out["closed"].append(c["epoch_id"])
            self._conn.execute("COMMIT")
        if out["opened"] or out["closed"]:
            logger.info("position epochs from snapshot: opened %s, closed %s", out["opened"], out["closed"])
        return out

    # --- corroboration of "flat" (incident resolution by POSITION_CLOSED, epoch close)

    def _snapshot_pair_tx(self) -> list[dict]:
        """The two most recent holdings_snapshots rows (any source; newest first), as dicts snapshot helpers accept."""
        rows = self._conn.execute(
            "SELECT id, taken_utc, source, connection_status, positions_json FROM holdings_snapshots ORDER BY id DESC LIMIT 2"
        ).fetchall()
        return [
            {
                "id": r["id"],
                "taken_utc": r["taken_utc"],
                "source": r["source"],
                "connection_status": r["connection_status"],
                "positions": _jload(r["positions_json"], []),
            }
            for r in rows
        ]

    def _flat_basis_tx(
        self,
        symbol: str,
        snap: dict | None,
        now_utc: dt.datetime,
        *,
        max_age_seconds: float,
        not_before: dt.datetime | None,
        epoch: dict | None,
        fills: list[dict],
    ) -> str | None:
        """Why `symbol` counts as flat, or None. `snap` must be a CONNECTED ibkr_paper snapshot no older than
        max_age_seconds, taken after not_before, showing the symbol at quantity <= 0. Then either
        (a) FLAT_TWO_SNAPSHOTS: the two most recent stored snapshots (distinct rows) are both ibkr_paper and CONNECTED,
            the newer is no older than max_age_seconds, the older was taken before the newer and at most max_age_seconds
            earlier, both were taken after not_before and both show the symbol at quantity <= 0; or
        (b) FLAT_SNAPSHOT_AND_FILLS: `epoch` was opened by desk fills and its counted desk fills net to <= 0 with at least
            one SELL (epoch_fills_net_flat).
        Caller holds self._lock."""
        sym = symbol.upper()
        taken = snapshot_taken_if_fresh(snap, now_utc, max_age_seconds)
        if taken is None or not snapshot_shows_flat(snap, sym) or (not_before is not None and taken <= not_before):
            return None
        pair = self._snapshot_pair_tx()
        if len(pair) == 2:
            newer, older = pair
            t_new = snapshot_taken_if_fresh(newer, now_utc, max_age_seconds)
            t_old = _parse_utc_or_none(older.get("taken_utc"))
            if (
                t_new is not None
                and t_old is not None
                and older.get("source") == "ibkr_paper"
                and str(older.get("connection_status") or "") == "CONNECTED"
                and t_old < t_new
                and (t_new - t_old).total_seconds() <= float(max_age_seconds)
                and (not_before is None or t_old > not_before)
                and snapshot_shows_flat(newer, sym)
                and snapshot_shows_flat(older, sym)
            ):
                return FLAT_TWO_SNAPSHOTS
        if epoch_fills_net_flat(fills, sym, epoch):
            return FLAT_SNAPSHOT_AND_FILLS
        return None

    def flat_basis(
        self,
        symbol: str,
        snap: dict | None,
        now_utc: dt.datetime,
        *,
        max_age_seconds: float,
        epoch_id: str | None = None,
        not_before: dt.datetime | None = None,
        fills: list[dict] | None = None,
    ) -> str | None:
        """Corroborated "flat" for an exit incident of `symbol` (see _flat_basis_tx). not_before is raised to the
        symbol's last counted fill and the epoch's opened_utc; an incident without a known epoch can only use (a)."""
        sym = symbol.upper()
        fills = self.counted_fills() if fills is None else fills
        epoch = next((e for e in self.list_position_epochs(sym) if e["epoch_id"] == epoch_id), None) if epoch_id else None
        times = [t for t in (not_before, _parse_utc_or_none((epoch or {}).get("opened_utc"))) if t is not None]
        for f in fills:
            if str(f.get("symbol") or "").upper() == sym:
                t = _parse_utc_or_none(f.get("fill_utc"))
                if t is not None:
                    times.append(t)
        with self._lock:
            return self._flat_basis_tx(
                sym, snap, now_utc, max_age_seconds=max_age_seconds, not_before=max(times) if times else None, epoch=epoch, fills=fills
            )

    # --- exit incidents

    @staticmethod
    def _incident_from_row(row: sqlite3.Row | dict | None) -> dict | None:
        if row is None:
            return None
        r = dict(row)
        reasons = _jload(r.get("reasons_json"), {}) or {}
        drives = _jload(r.get("drives_json"), {}) or {}
        return {
            "incident_id": r["incident_id"],
            "symbol": r["symbol"],
            "epoch_id": r["epoch_id"],
            "state": r["state"],
            "reasons": list(reasons.get("reasons") or []),
            "reasons_by_date": dict(reasons.get("by_date") or {}),
            "attempts": int(r["attempts"] or 0),
            "holds": int(r["holds"] or 0),
            "drives_by_date": dict(drives.get("by_date") or {}),
            "redrives_by_date": dict(drives.get("redrives_by_date") or {}),
            "drive_seq": int(r["drive_seq"] or 0),
            "last_drive_utc": r["last_drive_utc"],
            "last_redrive_session": drives.get("last_redrive_session"),
            **({exit_incident.SELL_REVIEW_KEY: drives[exit_incident.SELL_REVIEW_KEY]} if exit_incident.SELL_REVIEW_KEY in drives else {}),
            "next_review_utc": r["next_review_utc"],
            "opened_utc": r["opened_utc"],
            "updated_utc": r["updated_utc"],
            "escalated_utc": r["escalated_utc"],
            "resolved_utc": r["resolved_utc"],
            "resolution": r["resolution"],
            "last_event_id": r["last_event_id"],
            "last_order_ref": r["last_order_ref"],
            "last_reason": r["last_note"] or "",
        }

    def _write_incident_tx(self, inc: dict, now_s: str, *, insert: bool) -> None:
        vals = {
            "symbol": str(inc["symbol"]).upper(),
            "epoch_id": inc.get("epoch_id"),
            "state": inc["state"],
            "reasons_json": _jdump({"reasons": list(inc.get("reasons") or []), "by_date": inc.get("reasons_by_date") or {}}),
            "attempts": int(inc.get("attempts") or 0),
            "holds": int(inc.get("holds") or 0),
            "drive_seq": int(inc.get("drive_seq") or 0),
            "drives_json": _jdump(
                {
                    "by_date": inc.get("drives_by_date") or {},
                    "redrives_by_date": inc.get("redrives_by_date") or {},
                    "last_redrive_session": inc.get("last_redrive_session"),
                    # the SELL re-review marker (exit_incident.SELL_REVIEW_KEY) is stored only while set: rows without it
                    # are written exactly as before
                    **({exit_incident.SELL_REVIEW_KEY: inc[exit_incident.SELL_REVIEW_KEY]} if inc.get(exit_incident.SELL_REVIEW_KEY) else {}),
                }
            ),
            "last_drive_utc": inc.get("last_drive_utc"),
            "next_review_utc": inc.get("next_review_utc"),
            "opened_utc": inc["opened_utc"],
            "updated_utc": now_s,
            "escalated_utc": inc.get("escalated_utc"),
            "resolved_utc": inc.get("resolved_utc"),
            "resolution": inc.get("resolution"),
            "last_event_id": inc.get("last_event_id"),
            "last_order_ref": inc.get("last_order_ref"),
            "last_note": str(inc.get("last_reason") or "")[:500],
        }
        if insert:
            cols = ["incident_id", *vals]
            self._conn.execute(
                f"INSERT INTO position_exit_incidents ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                (inc["incident_id"], *vals.values()),
            )
        else:
            sets = ", ".join(f"{k} = ?" for k in vals)
            self._conn.execute(f"UPDATE position_exit_incidents SET {sets} WHERE incident_id = ?", (*vals.values(), inc["incident_id"]))

    def get_exit_incident(self, incident_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM position_exit_incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        return self._incident_from_row(row)

    def list_exit_incidents(self, *, open_only: bool = False, symbol: str | None = None, limit: int = 200) -> list[dict]:
        clauses, params = [], []
        if open_only:
            clauses.append("state != 'RESOLVED'")
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM position_exit_incidents {where} ORDER BY opened_utc DESC, rowid DESC LIMIT ?", (*params, int(limit))
            ).fetchall()
        return [self._incident_from_row(r) for r in rows]

    def _latest_incident_tx(self, symbol: str, epoch_id: str | None) -> dict | None:
        row = self._conn.execute(
            "SELECT * FROM position_exit_incidents WHERE symbol = ? AND COALESCE(epoch_id, '') = COALESCE(?, '')"
            " ORDER BY CASE WHEN state != 'RESOLVED' THEN 0 ELSE 1 END, opened_utc DESC, rowid DESC LIMIT 1",
            (symbol.upper(), epoch_id),
        ).fetchone()
        return self._incident_from_row(row)

    @_rollback_on_error
    def adopt_epochless_incident(self, symbol: str, epoch_id: str, now_utc: dt.datetime) -> str | None:
        """An open incident opened while the symbol had no known epoch takes the symbol's now-known open epoch (a label
        only; its state is not changed), unless that epoch already has an open incident. Returns its id, or None."""
        sym = symbol.upper()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            row = self._conn.execute(
                "SELECT incident_id FROM position_exit_incidents WHERE symbol = ? AND epoch_id IS NULL AND state != 'RESOLVED'"
                " ORDER BY opened_utc DESC LIMIT 1",
                (sym,),
            ).fetchone()
            taken = self._conn.execute(
                "SELECT 1 FROM position_exit_incidents WHERE symbol = ? AND epoch_id = ? AND state != 'RESOLVED'", (sym, epoch_id)
            ).fetchone()
            if row is None or taken is not None:
                self._conn.execute("COMMIT")
                return None
            self._conn.execute(
                "UPDATE position_exit_incidents SET epoch_id = ?, updated_utc = ? WHERE incident_id = ? AND epoch_id IS NULL",
                (epoch_id, _iso(now_utc) or "", row["incident_id"]),
            )
            self._conn.execute("COMMIT")
        logger.info("exit incident %s of %s adopted epoch %s", row["incident_id"], sym, epoch_id)
        return str(row["incident_id"])

    def latest_exit_incident(self, symbol: str, epoch_id: str | None) -> dict | None:
        """The open incident of (symbol, epoch), else the newest RESOLVED one (its per-date reasons still dedupe)."""
        with self._lock:
            return self._latest_incident_tx(symbol, epoch_id)

    def buy_blocking_incident(self, symbol: str) -> dict | None:
        """A non-RESOLVED incident of the symbol's CURRENT open epoch (or one opened without a known epoch while the
        symbol is held), which blocks a same-direction BUY (Phase 3 section B). An incident of a closed epoch never
        blocks."""
        cur = self.current_epoch(symbol)
        for inc in self.list_exit_incidents(open_only=True, symbol=symbol, limit=50):
            if inc.get("epoch_id") is None or (cur is not None and inc.get("epoch_id") == cur["epoch_id"]):
                return inc
        return None

    def has_pending_exit_event(self, symbol: str) -> bool:
        """A POSITION_EXIT event of the symbol still PENDING / PROCESSING / DEFERRED_TO_RTH."""
        sym = symbol.upper()
        with self._lock:
            rows = self._conn.execute(
                "SELECT symbols_json, payload_json FROM events WHERE event_type = 'POSITION_EXIT'"
                " AND status IN ('PENDING', 'PROCESSING', 'DEFERRED_TO_RTH')"
            ).fetchall()
        for r in rows:
            syms = [str(s).upper() for s in (_jload(r["symbols_json"], []) or [])]
            pl = _jload(r["payload_json"], {}) or {}
            if sym in syms or str(pl.get("symbol") or "").upper() == sym:
                return True
        return False

    @_rollback_on_error
    def apply_exit_incident_event(
        self,
        incident_id: str,
        event: exit_incident.IncidentEvent,
        now_utc: dt.datetime,
        cfg: object = None,
        *,
        last_event_id: str | None = None,
        last_order_ref: str | None = None,
        expected_last_order_ref: str | None = None,
    ) -> exit_incident.IncidentResult | None:
        """Read, apply_event (the only way a state changes) and write in one transaction. An illegal transition is
        refused (logged by exit_incident) and nothing is written. None when the incident does not exist, or when
        expected_last_order_ref is given and the row no longer names that order (checked inside this transaction, so an
        outcome of an older SELL never overwrites the state of a newer one); nothing is written then."""
        now_s = _iso(now_utc) or ""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            inc = self._incident_from_row(
                self._conn.execute("SELECT * FROM position_exit_incidents WHERE incident_id = ?", (incident_id,)).fetchone()
            )
            if inc is None:
                self._conn.execute("COMMIT")
                return None
            if expected_last_order_ref is not None and inc.get("last_order_ref") != expected_last_order_ref:
                self._conn.execute("COMMIT")
                logger.info(
                    "exit incident %s: %s for order %s not applied; the incident now names order %s",
                    incident_id,
                    getattr(event, "kind", event),
                    expected_last_order_ref,
                    inc.get("last_order_ref"),
                )
                return None
            res = exit_incident.apply_event(inc, event, now_utc, cfg)
            if res.legal:
                new = dict(res.incident)
                if last_event_id is not None:
                    new["last_event_id"] = last_event_id
                if last_order_ref is not None:
                    new["last_order_ref"] = last_order_ref
                self._write_incident_tx(new, now_s, insert=False)
            self._conn.execute("COMMIT")
        if res.legal and res.new_state != res.previous_state:
            logger.info("exit incident %s %s: %s -> %s (%s)", incident_id, inc["symbol"], res.previous_state, res.new_state, res.reason)
        return res

    def _insert_exit_event_tx(
        self, *, event_id: str, dedupe: str, sym: str, reason_code: str, headline: str, payload: dict, now_s: str, market_session: str
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO events (
                event_id, event_type, source, dedupe_key, published_utc, received_utc,
                market_session, symbols_json, headline, payload_json, status,
                deferred_until_utc, replay_mode, created_utc, updated_utc
            ) VALUES (?, 'POSITION_EXIT', 'exit_monitor', ?, ?, ?, ?, ?, ?, ?, 'PENDING', NULL, 0, ?, ?)
            """,
            (event_id, dedupe, now_s, now_s, market_session, _jdump([sym]), headline[:300], _jdump(payload), now_s, now_s),
        )

    @_rollback_on_error
    def record_exit_drive(
        self,
        *,
        symbol: str,
        epoch_id: str | None,
        drive: list[tuple[str, str, dict]],
        redrive: bool,
        ny_date: str,
        rth: bool,
        session_id: str | None,
        now_utc: dt.datetime,
        market_session: str,
        cfg: object = None,
        open_new_incident: bool = False,
        inherit_reasons_by_date: dict | None = None,
        record_reasons: bool = True,
    ) -> dict:
        """One drive of an exit incident, atomically: open the incident if needed, enqueue the POSITION_EXIT event(s)
        and record EV_DRIVE_RECORDED.

        drive: [(reason_code, detail, payload)]. A rule-1 drive (redrive False) enqueues one event per new reason under
        the daily key of cee5a6b (event id ev_exit_{SYM}_{REASON}_{NY date}, dedupe exit:{SYM}:{REASON}:{NY date}) when
        it is free; when that key already holds an event of this epoch (or one from before v3, without an epoch) the
        reason was already enqueued today and nothing is inserted; an event of another epoch gives a per-drive key
        (exit:{SYM}:{incident}:{n}:{REASON}). A re-drive enqueues one event under exit:{SYM}:{incident}:{n}. A rule-1
        event is never dropped because the incident refused the drive; a refused re-drive inserts nothing."""
        sym = symbol.upper()
        now_s = _iso(now_utc) or ""
        out: dict = {"incident_id": None, "inserted": [], "existing": [], "legal": False}
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            inc = self._latest_incident_tx(sym, epoch_id)
            insert = False
            if inc is None or inc["state"] == exit_incident.RESOLVED:
                if redrive:
                    self._conn.execute("COMMIT")
                    return out
                inherit = inherit_reasons_by_date if inherit_reasons_by_date else (inc or {}).get("reasons_by_date")
                inc = exit_incident.new_incident(
                    incident_id=new_id("xi"), symbol=sym, epoch_id=epoch_id, now_utc=now_utc, inherit_reasons_by_date=inherit
                )
                insert = True
            out["incident_id"] = inc["incident_id"]
            # a SELL re-review re-drive (record_reasons False, redrive only) records no reason: its reason_code is the
            # previous one, which is not true now and must not enter the per-date dedupe
            reasons = tuple(code for code, _d, _p in drive) if (record_reasons or not redrive) else ()
            res = exit_incident.apply_event(
                inc,
                exit_incident.IncidentEvent(
                    exit_incident.EV_DRIVE_RECORDED, reasons=reasons, ny_date=ny_date, redrive=redrive, rth=rth, session_id=session_id
                ),
                now_utc,
                cfg,
            )
            out["legal"] = res.legal
            if not res.legal and redrive:
                self._conn.execute("COMMIT")
                return out
            seq = res.incident.get("drive_seq") if res.legal else int(inc.get("drive_seq") or 0) + 1
            last_event_id = None
            for code, detail, payload in drive:
                pl = {**payload, "incident_id": inc["incident_id"], "epoch_id": epoch_id, "drive_seq": seq, "redrive": bool(redrive)}
                if redrive:
                    dedupe = exit_incident.exit_event_key(sym, inc["incident_id"], seq)
                    event_id = f"ev_exit_{sym}_{inc['incident_id']}_d{seq}"
                    if payload.get("sell_review_retry") is True:
                        # SELL re-review (exits._drive_incident): the trigger has cleared, so the headline does not
                        # present it as a firing exit; the neutral detail carries the context
                        headline = f"[出場重審 {code} 原觸發已解除 #{seq}] {sym}: {detail}"
                    else:
                        headline = f"[風控出場 {code} 重試 #{seq}] {sym}: {detail}"
                else:
                    dedupe = f"exit:{sym}:{code}:{ny_date}"
                    event_id = f"ev_exit_{sym}_{code}_{ny_date}"
                    headline = f"[風控出場 {code}] {sym}: {detail}"
                    existing = self._conn.execute(
                        "SELECT event_id, payload_json FROM events WHERE dedupe_key = ? OR event_id = ?", (dedupe, event_id)
                    ).fetchone()
                    if existing is not None:
                        prev_epoch = (_jload(existing["payload_json"], {}) or {}).get("epoch_id", None)
                        if prev_epoch is None or prev_epoch == epoch_id:
                            out["existing"].append(existing["event_id"])
                            last_event_id = existing["event_id"]
                            continue
                        dedupe = f"{exit_incident.exit_event_key(sym, inc['incident_id'], seq)}:{code}"
                        event_id = f"ev_exit_{sym}_{inc['incident_id']}_d{seq}_{code}"
                self._insert_exit_event_tx(
                    event_id=event_id,
                    dedupe=dedupe,
                    sym=sym,
                    reason_code=code,
                    headline=headline,
                    payload=pl,
                    now_s=now_s,
                    market_session=market_session,
                )
                out["inserted"].append((event_id, code, detail))
                last_event_id = event_id
            if res.legal:
                new = dict(res.incident)
                if last_event_id is not None:
                    new["last_event_id"] = last_event_id
                self._write_incident_tx(new, now_s, insert=insert)
            elif insert:
                self._write_incident_tx({**inc, "last_event_id": last_event_id}, now_s, insert=True)
            self._conn.execute("COMMIT")
        return out

    # --- exit monitor health (read-only view)

    def set_exit_monitor_health(self, value: dict, now_utc: dt.datetime) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._put_control_tx(EXIT_MONITOR_HEALTH_KEY, value, _iso(now_utc) or "")
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    def get_exit_monitor_health(self) -> dict | None:
        present, val = self._get_control(EXIT_MONITOR_HEALTH_KEY)
        return val if present and isinstance(val, dict) else None

    def migrate_legacy_files(self, cfg: dict, data_dir: Path = settings.DATA) -> dict:
        """Import legacy news.jsonl and decisions.jsonl once if the SQLite tables are empty."""
        from event_desk import taxonomy

        imported = {"news": 0, "decisions": 0}
        if self.get_desk_run() is not None:
            return imported  # started empty on purpose (new-run): the old files stay out
        news_path = data_dir / "news" / "news.jsonl"
        dec_path = data_dir / "decisions" / "decisions.jsonl"
        with self._lock:
            n_news = self._conn.execute("SELECT COUNT(*) FROM news_items").fetchone()[0]
            n_res = self._conn.execute("SELECT COUNT(*) FROM research_runs").fetchone()[0]
        if n_news == 0 and news_path.exists():
            for line in news_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                item = json.loads(line)
                mapped, reasons = taxonomy.match_news(item, cfg)
                recv = settings.parse_utc(item.get("fetched_utc") or item.get("published_utc") or settings.utcnow())
                self._insert_legacy_news_only(item, mapped, reasons, recv)
                imported["news"] += 1
        if n_res == 0 and dec_path.exists():
            for line in dec_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                d = json.loads(line)
                rid = str(d.get("decision_id") or new_id("legacy"))
                created = settings.parse_utc(d.get("created_utc") or settings.utcnow())
                self.create_research_run(
                    research_id=rid,
                    event_id=f"ev_legacy_{rid}",
                    trigger_type="LEGACY_BATCH",
                    trigger_source="legacy_cli",
                    as_of_utc=created,
                    started_utc=created,
                    provider=str(d.get("provider") or "claude_cli"),
                    model=",".join(d.get("models") or []) or "unknown",
                    prompt_version="legacy-v1",
                    target_symbols=[x.get("symbol") for x in d.get("decisions") or [] if x.get("symbol")],
                    trigger_snapshot={"as_of": d.get("as_of")},
                    holdings_snapshot={"source": "legacy"},
                    is_replay=False,
                    latency={"research_started_utc": _iso(created), "decision_utc": _iso(created)},
                )
                self.complete_research_run(
                    research_id=rid,
                    completed_utc=created,
                    status=str(d.get("status") or "OK"),
                    model=",".join(d.get("models") or []) or "unknown",
                    market_view=str(d.get("market_view") or ""),
                    no_trade_reason=d.get("no_trade_reason"),
                    decisions=d.get("decisions") or [],
                    errors=d.get("errors") or [],
                    latency={"research_started_utc": _iso(created), "decision_utc": _iso(created)},
                )
                for tc in d.get("tool_calls") or []:
                    self.add_tool_call(
                        research_id=rid,
                        step=int(tc.get("step") or 0),
                        tool_name=str(tc.get("tool") or ""),
                        args={},
                        why="",
                        called_utc=created,
                        duration_ms=0,
                        status="OK",
                        result_summary="legacy transcript summary unavailable",
                        result_snapshot={"legacy": True},
                    )
                imported["decisions"] += 1
        return imported

    @_rollback_on_error
    def _insert_legacy_news_only(self, item: dict, mapped: list[str], reasons: list[str], recv: dt.datetime) -> None:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            self._conn.execute(
                """
                INSERT OR IGNORE INTO news_items (
                    news_id, source, transport, published_utc, received_utc,
                    title, summary, url, raw_tickers_json, mapped_etfs_json, match_reasons_json
                ) VALUES (?, ?, 'legacy', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(item["id"]),
                    str(item.get("source") or ""),
                    _iso(item.get("published_utc")),
                    _iso(recv),
                    str(item.get("title") or ""),
                    str(item.get("summary") or ""),
                    str(item.get("url") or ""),
                    _jdump(item.get("tickers") or []),
                    _jdump(mapped),
                    _jdump(reasons),
                ),
            )
            self._conn.execute("COMMIT")

    # ------------------------------------------------------------------ schema v4: plan updates of held positions

    def last_flat_utc(self, symbol: str, as_of_utc: dt.datetime | None = None) -> dt.datetime | None:
        """The last time `symbol` was known flat, at or before as_of_utc (None: now): the later of (a) the newest
        closed_utc of the stored position_epochs (a broker-snapshot-corroborated close) and (b) the newest counted desk
        SELL fill that took the desk's net quantity to zero (positions.derive_epochs over counted fills; deterministic,
        it does not wait for snapshot corroboration). None when neither is known. Read-only."""
        sym = str(symbol or "").upper()
        times: list[dt.datetime] = []
        for r in self.list_position_epochs(sym):
            t = _parse_utc_or_none(r.get("closed_utc"))
            if t is not None and (as_of_utc is None or t <= as_of_utc):
                times.append(t)
        derived = positions.derive_epochs(self.counted_fills(as_of_utc))
        for e in derived["epochs"].get(sym, []):
            t = _parse_utc_or_none(e.get("closed_utc"))
            if t is not None:
                times.append(t)
        return max(times) if times else None

    def epoch_id_at(self, symbol: str, as_of_utc: dt.datetime | None = None) -> str | None:
        """The epoch_id of the position epoch of `symbol` open at as_of_utc (None: the current open epoch), else None."""
        if as_of_utc is None:
            cur = self.current_epoch(symbol)
            return cur.get("epoch_id") if cur else None
        best: dict | None = None
        for r in self.list_position_epochs(symbol):
            opened = _parse_utc_or_none(r.get("opened_utc"))
            closed = _parse_utc_or_none(r.get("closed_utc"))
            if opened is None or opened > as_of_utc or (r.get("closed_utc") and (closed is None or closed <= as_of_utc)):
                continue
            if best is None or int(r["n"]) > int(best["n"]):
                best = r
        return best.get("epoch_id") if best else None

    def plan_update_overlay(self, symbol: str, entry_key: str, as_of_utc: dt.datetime | None = None) -> dict | None:
        """The accepted plan updates that apply to the held position of one entry (symbol + entry_key), created at or
        before `as_of_utc` (None: all), per field: "stop" = the newest row that set a stop, "time" = the newest row that
        set a holding period (with its anchor), "latest" = the newest row, "count" = the number of applying rows; plus
        "raw_count" / "raw_max_id" over EVERY row of the entry key (the write check of record_plan_update uses those).
        None when no row applies. Read-only.

        A row applies only when (R5): its epoch_id equals the position epoch open at as_of_utc (now: the current open
        epoch) when both are known, and in every case it was created after the symbol was last flat (last_flat_utc:
        the later of a stored epoch close and the last counted desk SELL fill that took the net quantity to zero). So an
        update of an older entry_key, an older epoch, or a position the desk sold and that was re-bought by hand under
        the same entry key never applies."""
        sym = str(symbol or "").upper()
        key = str(entry_key or "")
        with self._lock:
            rows = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM position_plan_updates WHERE symbol = ? AND entry_key = ? ORDER BY id ASC", (sym, key)
                ).fetchall()
            ]
        if as_of_utc is not None:
            rows = [r for r in rows if (t := _parse_utc_or_none(r.get("created_utc"))) is not None and t <= as_of_utc]
        if not rows:
            return None
        raw_count, raw_max_id = len(rows), max(int(r["id"]) for r in rows)
        cur_epoch = self.epoch_id_at(sym, as_of_utc)
        flat = self.last_flat_utc(sym, as_of_utc)
        applying = []
        for r in rows:
            created = _parse_utc_or_none(r.get("created_utc"))
            if created is None or (flat is not None and created <= flat):
                continue
            if r.get("epoch_id") and cur_epoch and r["epoch_id"] != cur_epoch:
                continue
            applying.append(r)
        if not applying:
            return None
        stop = next((r for r in reversed(applying) if r.get("stop_pct") not in (None, "")), None)
        time_row = next((r for r in reversed(applying) if r.get("holding_days") is not None), None)
        return {
            "stop": stop,
            "time": time_row,
            "latest": applying[-1],
            "count": len(applying),
            "raw_count": raw_count,
            "raw_max_id": raw_max_id,
        }

    def plan_update_write_basis(self, symbol: str, entry_key: str) -> tuple[int, int | None]:
        """(number of rows, newest id) of every plan update row of symbol + entry_key: what record_plan_update checks
        CAP and PLAN_CHANGED against (raw rows, so a stale row of an old epoch still counts toward the cap). Read-only."""
        with self._lock:
            agg = self._conn.execute(
                "SELECT COUNT(*) AS n, MAX(id) AS last_id FROM position_plan_updates WHERE symbol = ? AND entry_key = ?",
                (str(symbol or "").upper(), str(entry_key or "")),
            ).fetchone()
        return int(agg["n"] or 0), (int(agg["last_id"]) if agg["last_id"] is not None else None)

    def list_plan_updates(self, symbol: str | None = None, limit: int = 200) -> list[dict]:
        """Plan update rows, newest first (read-only view)."""
        with self._lock:
            if symbol:
                cur = self._conn.execute(
                    "SELECT * FROM position_plan_updates WHERE symbol = ? ORDER BY id DESC LIMIT ?", (str(symbol).upper(), int(limit))
                )
            else:
                cur = self._conn.execute("SELECT * FROM position_plan_updates ORDER BY id DESC LIMIT ?", (int(limit),))
            return [dict(r) for r in cur.fetchall()]

    @_rollback_on_error
    def record_plan_update(self, row: dict, *, max_updates: int, expected_latest_id: int | None) -> dict:
        """Write one accepted plan update in one transaction. Nothing is written when research_id + symbol already has a
        row (a retried run: DUPLICATE), when the entry already holds max_updates rows (CAP), or when another update of
        the same entry was written after the caller read expected_latest_id, i.e. the caller checked the new stop against
        an older plan (PLAN_CHANGED). Returns {"written": bool, "reason": str, "id": int | None}."""
        sym = str(row["symbol"]).upper()
        key = str(row["entry_key"])
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            if self._conn.execute(
                "SELECT 1 FROM position_plan_updates WHERE research_id = ? AND symbol = ?", (str(row["research_id"]), sym)
            ).fetchone():
                self._conn.execute("COMMIT")
                return {"written": False, "reason": "DUPLICATE", "id": None}
            agg = self._conn.execute(
                "SELECT COUNT(*) AS n, MAX(id) AS last_id FROM position_plan_updates WHERE symbol = ? AND entry_key = ?", (sym, key)
            ).fetchone()
            n = int(agg["n"] or 0)
            last_id = int(agg["last_id"]) if agg["last_id"] is not None else None
            if n >= int(max_updates):
                self._conn.execute("COMMIT")
                return {"written": False, "reason": "CAP", "id": None}
            if last_id != expected_latest_id:
                self._conn.execute("COMMIT")
                return {"written": False, "reason": "PLAN_CHANGED", "id": None}
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO position_plan_updates (
                    symbol, entry_key, epoch_id, research_id, event_id, reason_code, anchor_ny_date,
                    holding_days, stop_pct, prev_holding_days, prev_stop_pct, created_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sym,
                    key,
                    row.get("epoch_id"),
                    str(row["research_id"]),
                    str(row["event_id"]),
                    str(row["reason_code"]),
                    str(row["anchor_ny_date"]),
                    row.get("holding_days"),
                    None if row.get("stop_pct") is None else str(row["stop_pct"]),
                    row.get("prev_holding_days"),
                    None if row.get("prev_stop_pct") is None else str(row["prev_stop_pct"]),
                    _iso(row["created_utc"]),
                ),
            )
            self._conn.execute("COMMIT")
            if not cur.rowcount:
                return {"written": False, "reason": "DUPLICATE", "id": None}
            return {"written": True, "reason": "WRITTEN", "id": int(cur.lastrowid)}
