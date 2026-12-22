"""Copy the desk's records into a DuckDB file for reports. The trading database is only read.

    deskreports\\.venv\\Scripts\\python.exe deskreports\\build.py                 current run
    deskreports\\.venv\\Scripts\\python.exe deskreports\\build.py --db=PATH       an archived run (data/desk/archive/.../desk.db)

Writes data/desk/reports/desk.duckdb (or --out=PATH), replacing the previous copy, and prints a short summary. Safe while the
desk runs. The tables are the desk's own; the views to start from are:

    order_costs     each filled order: value, fee and slippage against the price at the decision
    ai_by_trigger   AI reviews, BUY decisions and filled BUYs per trigger
    daily_profit    account value and profit per New York day
    buys_refused    BUYs the risk checks refused, with the reasons

Left out on purpose: news, price bars, macro snapshots and the AI's input snapshots (large, and not needed here).
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import duckdb

DESK = Path(__file__).resolve().parents[1] / "data" / "desk"
TABLES = (
    "orders",
    "order_fills",
    "research_runs",
    "risk_checks",
    "events",
    "daily_pnl",
    "reconcile_runs",
    "position_epochs",
    "position_exit_incidents",
    "kline_watches",
    "buy_cap_records",
    "desk_control",
)
LEFT_OUT_COLUMNS = {"trigger_snapshot_json", "holdings_snapshot_json", "payload_json", "quote_snapshot_json", "account_snapshot_json"}
VIEWS = """
CREATE VIEW order_costs AS
SELECT o.order_ref, o.symbol, o.action, f.first_fill_utc, f.quantity,
       f.value_usd / f.quantity AS avg_price, TRY_CAST(o.decision_ref_price AS DECIMAL(18,4)) AS decision_price,
       f.value_usd, f.fee_usd, f.fee_known, 100 * f.fee_usd / f.value_usd AS fee_pct,
       (f.value_usd - f.quantity * TRY_CAST(o.decision_ref_price AS DECIMAL(18,4))) * CASE o.action WHEN 'BUY' THEN 1 ELSE -1 END AS slippage_usd
FROM orders o JOIN (
    SELECT order_ref, MIN(fill_utc) AS first_fill_utc, SUM(filled_qty)::BIGINT AS quantity,
           SUM(filled_qty * CAST(fill_price AS DECIMAL(18,4))) AS value_usd,
           COALESCE(SUM(CAST(commission AS DECIMAL(18,6))), 0) AS fee_usd, COUNT(commission) = COUNT(*) AS fee_known
    FROM order_fills WHERE COALESCE(superseded, 0) = 0 GROUP BY order_ref) f USING (order_ref)
WHERE COALESCE(o.is_replay, 0) = 0;
CREATE VIEW ai_by_trigger AS
SELECT r.trigger_type, COUNT(*) AS reviews,
       COUNT(*) FILTER (WHERE regexp_matches(COALESCE(r.decisions_json, ''), '"action":\\s*"BUY"')) AS buy_decisions,
       COUNT(*) FILTER (WHERE r.research_id IN (SELECT research_id FROM orders WHERE action = 'BUY' AND status = 'FILLED')) AS buys_filled
FROM research_runs r WHERE COALESCE(r.is_replay, 0) = 0 GROUP BY 1;
CREATE VIEW daily_profit AS
SELECT CAST(trade_date AS DATE) AS trade_date, CAST(nlv_usd AS DECIMAL(18,2)) AS nlv_usd, CAST(daily_pnl_usd AS DECIMAL(18,2)) AS daily_pnl_usd,
       CAST(cum_pnl_usd AS DECIMAL(18,2)) AS cum_pnl_usd, CAST(cum_pnl_pct AS DECIMAL(18,2)) AS cum_pnl_pct, fills_count FROM daily_pnl;
CREATE VIEW buys_refused AS
SELECT checked_utc, symbol, reasons_json AS reasons FROM risk_checks WHERE action = 'BUY' AND approved = 0;
"""


def _copy_table(src: sqlite3.Connection, dst: duckdb.DuckDBPyConnection, table: str, folder: Path) -> None:
    cols = [(r[1], "BIGINT" if "INT" in str(r[2]).upper() else "VARCHAR") for r in src.execute(f"PRAGMA table_info({table})")]
    cols = [c for c in cols if c[0] not in LEFT_OUT_COLUMNS]
    if not cols:
        return  # an older database without this table
    names = ", ".join(f'"{n}"' for n, _ in cols)
    path = folder / f"{table}.jsonl"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for row in src.execute(f"SELECT {names} FROM {table}"):
            f.write(json.dumps({n: None if v is None else str(v) for (n, _), v in zip(cols, row, strict=True)}) + "\n")
    spec = "{" + ", ".join(f"'{n}': 'VARCHAR'" for n, _ in cols) + "}"
    casts = ", ".join(f'CAST("{n}" AS {t}) AS "{n}"' for n, t in cols)
    dst.execute(
        f"CREATE TABLE {table} AS SELECT {casts} FROM read_json(?, format='newline_delimited', columns={spec}, maximum_object_size=50000000)",
        [str(path)],
    )


def build(db: Path, out: Path) -> Path:
    db, out = Path(db), Path(out)
    if not db.is_file():
        raise FileNotFoundError(f"no desk database at {db}")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    tmp.unlink(missing_ok=True)
    src = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    try:
        src.execute("BEGIN")  # one consistent moment for every table
        with tempfile.TemporaryDirectory() as folder, duckdb.connect(str(tmp)) as dst:
            for table in TABLES:
                _copy_table(src, dst, table, Path(folder))
            dst.execute(VIEWS)
        os.replace(tmp, out)
    finally:
        src.close()
        tmp.unlink(missing_ok=True)
    return out


def summary(out: Path, show) -> None:
    with duckdb.connect(str(out), read_only=True) as con:
        n, value, fees, slip, unknown = con.execute(
            "SELECT COUNT(*), SUM(value_usd), SUM(fee_usd), SUM(slippage_usd), COUNT(*) FILTER (WHERE NOT fee_known) FROM order_costs"
        ).fetchone()
        show(f"Filled orders: {n}")
        if n:
            show(f"Traded USD {value:,.2f}; fees USD {fees:,.2f} ({100 * fees / value:.2f}%)")
            show(f"Slippage USD {slip or 0:,.2f} (minus = better than the decision price)")
            if unknown:
                show(f"IBKR has not reported the full fee of {unknown} of these orders, so the real fees are higher")
        for row in con.execute("SELECT * FROM ai_by_trigger ORDER BY reviews DESC").fetchall():
            show(f"{row[0]}: {row[1]} AI reviews, {row[2]} BUY decisions, {row[3]} filled")
        last = con.execute("SELECT * FROM daily_profit ORDER BY trade_date DESC LIMIT 1").fetchone()
        if last:
            show(f"{last[0]}: account USD {last[1]:,.2f}, profit since the start USD {last[3]:,.2f} ({last[4]:.2f}%)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=DESK / "desk.db")
    ap.add_argument("--out", type=Path, default=DESK / "reports" / "desk.duckdb")
    args = ap.parse_args()
    try:
        out = build(args.db, args.out)
    except (OSError, sqlite3.Error, duckdb.Error) as exc:
        print(f"Report not built: {exc}")
        return 1
    print(f"Report: {out}")
    summary(out, print)
    return 0


if __name__ == "__main__":
    sys.exit(main())
