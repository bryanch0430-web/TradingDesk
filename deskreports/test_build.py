"""Run: deskreports\\.venv\\Scripts\\python.exe -m pytest deskreports -o addopts=""  (offline, temporary files only)."""

import hashlib
import json
import sqlite3
import sys
from pathlib import Path

import duckdb
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import build  # noqa: E402

SCHEMA = """
CREATE TABLE orders (order_ref TEXT, research_id TEXT, symbol TEXT, action TEXT, quantity INTEGER, decision_ref_price TEXT, status TEXT,
  created_utc TEXT, is_replay INTEGER);
CREATE TABLE order_fills (fill_id TEXT, order_ref TEXT, symbol TEXT, action TEXT, filled_qty INTEGER, fill_price TEXT, fill_utc TEXT,
  commission TEXT, superseded INTEGER);
CREATE TABLE research_runs (research_id TEXT, trigger_type TEXT, started_utc TEXT, status TEXT, decisions_json TEXT, is_replay INTEGER,
  trigger_snapshot_json TEXT);
CREATE TABLE risk_checks (risk_id TEXT, symbol TEXT, action TEXT, approved INTEGER, checked_utc TEXT, reasons_json TEXT);
CREATE TABLE daily_pnl (trade_date TEXT, nlv_usd TEXT, daily_pnl_usd TEXT, cum_pnl_usd TEXT, cum_pnl_pct TEXT, fills_count INTEGER);
CREATE TABLE desk_control (key TEXT, value_json TEXT, updated_utc TEXT);
CREATE TABLE macro_snapshots (x TEXT);
"""


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "desk.db"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    buy, sell = '[{"action": "BUY",\n "symbol": "FAZ", "note": "a, \\"b\\""}]', "[]"
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?,?,?,?,?)", [
        ("b", "r1", "FAZ", "BUY", 5, "36.00", "FILLED", "2026-12-23T15:00:00+00:00", 0),
        ("s", "r2", "FAZ", "SELL", 5, "38.00", "FILLED", "2026-12-23T18:00:00+00:00", 0),
        ("x", "r3", "TNA", "BUY", 5, "50", "REJECTED", "2026-12-23T18:00:00+00:00", 0),
    ])  # fmt: skip
    con.executemany("INSERT INTO order_fills VALUES (?,?,?,?,?,?,?,?,?)", [
        ("f1", "b", "FAZ", "BUY", 2, "36.10", "2026-12-23T15:00:02+00:00", "1.00", 0),
        ("f2", "b", "FAZ", "BUY", 3, "36.10", "2026-12-23T15:00:03+00:00", None, 0),
        ("f3", "s", "FAZ", "SELL", 5, "37.90", "2026-12-23T18:00:03+00:00", "1.00", 0),
        ("f3old", "s", "FAZ", "SELL", 5, "30", "2026-12-23T18:00:03+00:00", "9", 1),
    ])  # fmt: skip
    con.executemany("INSERT INTO research_runs VALUES (?,?,?,?,?,?,?)", [
        ("r1", "MTF_SETUP", "t", "OK", buy, 0, "big"), ("r2", "NEWS", "t", "OK", sell, 0, "big"), ("r9", "NEWS", "t", "OK", buy, 1, "big"),
    ])  # fmt: skip
    con.execute("INSERT INTO risk_checks VALUES ('k','TNA','BUY',0,'2026-12-23T18:00:00+00:00','[\"too small\"]')")
    con.execute("INSERT INTO daily_pnl VALUES ('2026-12-23','1284.00','1.95','1.95','0.15',3)")
    con.execute("INSERT INTO desk_control VALUES ('DESK_RUN', ?, 't')", (json.dumps({"practice": {"start_hkd": "10000"}}),))
    con.commit()
    con.close()
    return path


def _q(out, sql):
    con = duckdb.connect(str(out), read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_costs_per_order(db, tmp_path):
    out = build.build(db, tmp_path / "r" / "desk.duckdb")
    rows = _q(out, "SELECT order_ref, value_usd, fee_usd, fee_known, slippage_usd FROM order_costs ORDER BY order_ref")
    assert [(r[0], float(r[1]), float(r[2]), r[3], float(r[4])) for r in rows] == [
        ("b", 180.5, 1.0, False, 0.5),  # paid 0.10 more than decided, on 5 shares; one part's fee is not reported
        ("s", 189.5, 1.0, True, 0.5),  # received 0.10 less
    ]


def test_ai_use_daily_profit_and_refusals(db, tmp_path):
    out = build.build(db, tmp_path / "desk.duckdb")
    rows = _q(out, "SELECT trigger_type, reviews, buy_decisions, buys_filled FROM ai_by_trigger ORDER BY 1")
    assert rows == [("MTF_SETUP", 1, 1, 1), ("NEWS", 1, 0, 0)]
    assert [float(x) for x in _q(out, "SELECT nlv_usd, daily_pnl_usd FROM daily_profit")[0]] == [1284.0, 1.95]
    assert _q(out, "SELECT symbol, reasons FROM buys_refused") == [("TNA", '["too small"]')]
    assert json.loads(_q(out, "SELECT value_json FROM desk_control")[0][0])["practice"]["start_hkd"] == "10000"


def test_the_source_is_not_changed_and_heavy_or_market_tables_stay_out(db, tmp_path):
    before = hashlib.sha256(db.read_bytes()).hexdigest()
    out = build.build(db, tmp_path / "desk.duckdb")
    assert hashlib.sha256(db.read_bytes()).hexdigest() == before
    tables = {r[0] for r in _q(out, "SELECT table_name FROM information_schema.tables")}
    assert "macro_snapshots" not in tables and "orders" in tables
    assert "trigger_snapshot_json" not in {r[0] for r in _q(out, "SELECT column_name FROM information_schema.columns")}


def test_a_rebuild_replaces_the_report_and_a_failed_one_keeps_it(db, tmp_path):
    out = build.build(db, tmp_path / "desk.duckdb")
    build.build(db, out)
    good = out.read_bytes()
    with pytest.raises(FileNotFoundError):
        build.build(tmp_path / "missing.db", out)
    assert out.read_bytes() == good and not list(tmp_path.glob("*.tmp"))


def test_an_empty_new_database_builds(db, tmp_path):
    con = sqlite3.connect(db)
    for t in ("orders", "order_fills", "research_runs", "risk_checks", "daily_pnl", "desk_control"):
        con.execute(f"DELETE FROM {t}")
    con.commit()
    con.close()
    out = build.build(db, tmp_path / "desk.duckdb")
    assert _q(out, "SELECT COUNT(*) FROM order_costs") == [(0,)]
    build.summary(out, print)
