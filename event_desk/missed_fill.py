"""Record one SELL fill the desk never saw, from the broker's own statement, so the next reconcile can match again.

    python -m event_desk.missed_fill
        list the orders this command can fix
    python -m event_desk.missed_fill --order-ref=REF --price=P --time=2026-12-21T09:30:01-05:00 [--commission=C]
        preview: checks everything, writes nothing, prints a confirmation code
    ... the same line plus --confirm=CODE
        back up desk.db, then record the fill (the worker must be stopped)

When it is needed: an order filled while the desk or IB Gateway was off, and the broker no longer returns that execution.
The desk then holds shares the account does not, every reconcile is MISMATCH and every BUY is refused.

It can only move the desk TOWARDS the broker: the newest full-coverage reconcile run must name the order as unresolved,
and the desk must count exactly the missing quantity more than the broker reports. Symbol, side and quantity come from
the desk's order row, never from the caller. The write goes through store.record_fill_ex. It never clears
RECONCILIATION_REQUIRED: only the next OK reconcile does. It uses no broker, network, model or credentials.

Known limit: the fill id is made up ("manual:<order ref>"). Should the broker ever report the real execution later, the
order is over-filled and the lock comes back.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import socket
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from event_desk import backup, commission, lease, ledger, order_state, settings
from event_desk import store as store_mod

AUDIT_NAME = "manual_fills.jsonl"  # next to desk.db
LEASE_TTL_SECONDS = 120.0
PRICE_WARN = Decimal("0.20")  # a typo guard only
OPEN, CLOSE = dt.time(9, 30), dt.time(16, 0)


class Refused(Exception):
    """The fill cannot be recorded; nothing was written."""


@dataclass(frozen=True)
class Plan:
    order: dict
    quantity: int
    price: Decimal
    fill_utc: dt.datetime
    commission: Decimal | None
    run_id: str
    working: tuple[str, ...]  # other orders still at the broker: the desk must keep running for them
    left_over: tuple[str, ...]  # mismatches this fill does not explain
    pnl: dict

    @property
    def token(self) -> str:
        parts = (self.order["order_ref"], self.quantity, self.price, self.fill_utc.isoformat(), self.commission)
        return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:8]

    @property
    def fill(self) -> dict:
        ref = self.order["order_ref"]
        return {
            "fill_id": f"manual:{ref}",
            "order_ref": ref,
            "filled_qty": self.quantity,
            "fill_price": str(self.price),
            "fill_utc": self.fill_utc,
            "commission": None if self.commission is None else str(self.commission),
            "commission_status": commission.UNAVAILABLE if self.commission is None else commission.REPORTED,
            "exchange": "MANUAL",
        }


def _read(db: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _evidence(con: sqlite3.Connection) -> tuple[dict, list[dict]]:
    """The newest reconcile run that read orders, executions and positions, and its mismatches."""
    row = con.execute(
        "SELECT * FROM reconcile_runs WHERE completed_utc IS NOT NULL AND open_orders_ok = 1 AND executions_ok = 1 AND positions_ok = 1"
        " ORDER BY started_utc DESC, rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise Refused("no complete reconcile run yet: start the desk with IB Gateway connected first")
    return dict(row), list(json.loads(row["details_json"] or "{}").get("mismatches") or [])


def _unresolved(mismatches: list[dict]) -> set[str]:
    return {str(m.get("order_ref")) for m in mismatches if m.get("kind") == "UNRESOLVED_ACTIVE_ORDER"}


def _active_orders(con: sqlite3.Connection) -> list[dict]:
    statuses = sorted(order_state.ACTIVE_STATUSES)
    marks = ",".join("?" for _ in statuses)
    return [dict(r) for r in con.execute(f"SELECT * FROM orders WHERE is_replay = 0 AND status IN ({marks}) ORDER BY created_utc", statuses)]


def _fills(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT rowid AS rowid, * FROM order_fills ORDER BY fill_utc, rowid")]


def _parse_price(raw: str) -> Decimal:
    price = commission.to_decimal(raw)
    if price is None or price <= 0:
        raise Refused(f"price must be a number above 0, got {raw!r}")
    return price


def _parse_commission(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    amount = commission.to_decimal(raw)
    if amount is None or not 0 <= amount <= commission.DEFAULT_MAX_COMMISSION:
        raise Refused(f"commission must be the USD amount paid, as a positive number (statements often show it as negative), got {raw!r}")
    return amount


def _parse_time(raw: str) -> dt.datetime:
    try:
        ts = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise Refused(f"time is not readable: {raw!r}; use for example 2026-12-21T09:30:01-05:00") from None
    if ts.tzinfo is None:
        raise Refused("time needs its UTC offset, for example -05:00 for New York in winter or +08:00 for Taipei")
    return ts.astimezone(dt.timezone.utc)


def _check_time(order: dict, ts: dt.datetime, run: dict) -> None:
    sent = settings.parse_utc(order["sent_utc"] or order["created_utc"])
    if ts <= sent:
        raise Refused(f"that time is before the order was sent ({sent:%Y-%m-%d %H:%M} UTC)")
    ny = ts.astimezone(settings.NY)
    target = order["target_session_date"]
    if target and ny.date().isoformat() != target:
        raise Refused(f"the order was for the New York session of {target}, but that time is {ny:%Y-%m-%d %H:%M} New York")
    if not OPEN <= ny.time() <= CLOSE:
        raise Refused(f"that time is {ny:%H:%M} New York, outside the 09:30-16:00 session")
    if ts >= settings.parse_utc(run["started_utc"]):
        raise Refused("that time is after the desk's last full check of the account, so that check cannot confirm it")


def _check_order(row: sqlite3.Row | None, order_ref: str) -> dict:
    if row is None:
        raise Refused(f"no such order: {order_ref}")
    order = dict(row)
    if order["is_replay"] or order["source_mode"] != ledger.LIVE_SOURCE_MODE:
        raise Refused("that is a replay order, not one sent to the broker")
    if order["action"] != "SELL":
        raise Refused("only a missed SELL can be recorded here")
    if order["status"] not in order_state.SENT_ACTIVE_STATUSES:
        raise Refused(f"the order is {order['status']}; there is nothing to record")
    return order


def _check_gap(order: dict, missing: int, mismatches: list[dict], fills: list[dict]) -> dict:
    """The position mismatch this fill explains: the desk counts exactly `missing` shares more than the broker."""
    symbol = order["symbol"]
    if order["order_ref"] not in _unresolved(mismatches):
        raise Refused("the last full check of the account does not list this order as unresolved")
    gap = next((m for m in mismatches if m.get("kind") == "POSITION_MISMATCH" and m.get("symbol") == symbol), None)
    if gap is None:
        raise Refused(f"the last full check of the account does not show a different {symbol} position, so the shares did not leave")
    broker_qty, implied = commission.to_decimal(gap.get("broker_qty")), commission.to_decimal(gap.get("implied_qty"))
    implied_now = ledger.implied_positions(ledger.build_broker_ledger(fills)).get(symbol, Decimal(0))
    if broker_qty is None or implied is None or implied != implied_now:
        raise Refused(f"the desk's {symbol} records changed since its last full check of the account; let it check again first")
    if implied - broker_qty != missing:
        raise Refused(f"the desk counts {implied - broker_qty} {symbol} more than the broker, but this order is missing {missing}")
    return gap


def _pnl(fills: list[dict], order: dict, fill: dict) -> dict:
    """The desk's own ledger figures of the trade this fill belongs to, with the fill added in memory only."""
    new = {**fill, "fill_utc": fill["fill_utc"].isoformat(), "symbol": order["symbol"], "action": order["action"]}
    new |= {"rowid": max((r["rowid"] for r in fills), default=0) + 1, "broker_exec_id": fill["fill_id"], "exec_revision": 0, "superseded": 0}
    for entry in ledger.build_broker_ledger([*fills, new])["entries"]:
        if any(f["fill_id"] == fill["fill_id"] for f in entry["fills"]):
            return entry
    raise Refused("the desk's ledger does not accept this fill")


def build_plan(con: sqlite3.Connection, order_ref: str, price: str, time: str, commission_usd: str | None) -> Plan:
    """Every check, reads only. Raises Refused."""
    order = _check_order(con.execute("SELECT * FROM orders WHERE order_ref = ?", (order_ref,)).fetchone(), order_ref)
    run, mismatches = _evidence(con)
    if run["result"] != "MISMATCH":
        raise Refused(f"the last full check of the account was {run['result']}; there is nothing to fix")
    missing = int(order["quantity"]) - int(order["filled_qty"] or 0)
    fills = _fills(con)
    gap = _check_gap(order, missing, mismatches, fills)
    fill_utc = _parse_time(time)
    _check_time(order, fill_utc, run)
    unresolved = _unresolved(mismatches)
    plan = Plan(
        order=order,
        quantity=missing,
        price=_parse_price(price),
        fill_utc=fill_utc,
        commission=_parse_commission(commission_usd),
        run_id=run["run_id"],
        working=tuple(o["order_ref"] for o in _active_orders(con) if o["order_ref"] not in unresolved),
        left_over=tuple(
            f"{m.get('kind')} {m.get('order_ref') or m.get('symbol') or ''}".strip()
            for m in mismatches
            if m is not gap and m.get("order_ref") != order_ref
        ),
        pnl={},
    )
    return replace(plan, pnl=_pnl(fills, order, plan.fill))


def _pnl_text(entry: dict) -> str:
    gross, net = entry["gross_trading_pnl"], entry["observed_net_trading_pnl"]
    if gross is None:
        return "not defined"
    return f"{gross:+.2f} USD before commissions, " + ("net unknown (a commission is missing)" if net is None else f"{net:+.2f} USD after")


def _describe(plan: Plan, out: Callable[[str], None]) -> None:
    o, ts, fmt = plan.order, plan.fill_utc, "%Y-%m-%d %H:%M:%S"
    ny, tpe = ts.astimezone(settings.NY), ts.astimezone(settings.TAIPEI)
    out(f"Fill to record: SELL {plan.quantity} {o['symbol']} at {plan.price} USD")
    out(f"  order       {o['order_ref']} (now {o['status']})")
    out(f"  filled      {ts.strftime(fmt)} UTC = {ny.strftime(fmt)} New York = {tpe.strftime(fmt)} Taipei")
    out("  commission  " + ("unknown (stored as unknown, not 0)" if plan.commission is None else f"{plan.commission} USD"))
    out(f"  trade P&L   {_pnl_text(plan.pnl)}")
    out(f"  evidence    reconcile run {plan.run_id}: the broker no longer holds these shares")
    ref = commission.to_decimal(o["decision_ref_price"])
    if ref and abs(plan.price / ref - 1) > PRICE_WARN:
        out(f"  WARNING: the price is {plan.price / ref - 1:+.0%} from the price when the sale was decided ({ref}). Check it.")
    for item in plan.left_over:
        out(f"  NOTE: this does not fix {item}; BUYs stay locked until that is solved too")
    for item in plan.working:
        out(f"  NOTE: {item} is still working. Keep the desk running until it ends; recording is refused before that.")


def _record(store: store_mod.DeskStore, held: lease.Lease, db: Path, plan: Plan, now, out: Callable[[str], None]) -> int:
    copy = backup.online_backup(db, db.parent / "backups", now_utc=now())
    out(f"Backup: {copy.path}")
    store.assert_worker_lease(held, now_utc=now())
    res = store.record_fill_ex(**plan.fill)
    status = store.get_order(plan.order["order_ref"])["status"]
    audit = {
        "at_utc": now().isoformat(),
        "order_ref": plan.order["order_ref"],
        "quantity": plan.quantity,
        "price": str(plan.price),
        "fill_utc": plan.fill_utc.isoformat(),
        "commission": plan.fill["commission"],
        "run_id": plan.run_id,
        "backup": str(copy.path),
        "result": res,
    }
    with open(db.parent / AUDIT_NAME, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(audit, ensure_ascii=False) + "\n")
    if not res["inserted"] or res["anomaly"] or status != order_state.FILLED:
        out(f"PROBLEM: the order is {status} after the write ({res}). Do not start the desk; restore the backup above.")
        return 1
    out("Recorded. The order is FILLED. BUYs stay locked until the desk starts and its next check of the account is OK.")
    return 0


def _check_confirmed(plan: Plan, token: str) -> None:
    if token != plan.token:
        raise Refused("the --confirm code does not belong to these values; run the preview again")
    if plan.working:
        raise Refused(f"still working at the broker: {', '.join(plan.working)}. Keep the desk running until it ends.")


def _apply(db: Path, args: tuple, token: str, now: Callable[[], dt.datetime], out: Callable[[str], None]) -> int:
    with store_mod.DeskStore(db) as store:
        try:
            held = store.acquire_worker_lease(
                worker_instance_id=f"cli-missed-fill-{lease.new_instance_id()[:12]}",
                ttl_seconds=LEASE_TTL_SECONDS,
                now_utc=now(),
                pid=os.getpid(),
                host=socket.gethostname(),
            )
        except lease.LeaseHeld as exc:
            raise Refused(f"the desk worker is running (pid {exc.pid}). Stop the desk, wait 90 seconds and try again.") from None
        try:
            con = _read(db)
            try:
                plan = build_plan(con, *args)  # checked again, now that no worker can write
            finally:
                con.close()
            _check_confirmed(plan, token)
            return _record(store, held, db, plan, now, out)
        finally:
            store.release_worker_lease(held, now_utc=now())


def _list(con: sqlite3.Connection, out: Callable[[str], None]) -> None:
    refs = _unresolved(_evidence(con)[1])
    rows = [o for o in _active_orders(con) if o["order_ref"] in refs and o["action"] == "SELL"]
    if not rows:
        out("No missed SELL to record.")
    for o in rows:
        out(f"{o['order_ref']}: SELL {o['quantity']} {o['symbol']}, session {o['target_session_date'] or '-'}, now {o['status']}")


def main(
    argv: list[str] | None = None,
    *,
    db_path: Path | None = None,
    now: Callable[[], dt.datetime] = settings.utcnow,
    out: Callable[[str], None] = print,
) -> int:
    ap = argparse.ArgumentParser(prog="python -m event_desk.missed_fill", description="Record one SELL fill the desk never saw.")
    ap.add_argument("--order-ref")
    ap.add_argument("--price", help="average fill price in USD")
    ap.add_argument("--time", help="fill time with its UTC offset, e.g. 2026-12-21T09:30:01-05:00")
    ap.add_argument("--commission", help="USD paid, positive; leave out if unknown")
    ap.add_argument("--confirm", help="the code printed by the preview")
    a = ap.parse_args(argv)
    db = Path(db_path or settings.DB_PATH)
    try:
        if not db.is_file():
            raise Refused(f"database not found: {db}")
        con = _read(db)
        try:
            if not a.order_ref:
                _list(con, out)
                return 0
            if a.price is None or a.time is None:
                raise Refused("--price and --time are needed, from the broker's statement")
            args = (a.order_ref, a.price, a.time, a.commission)
            plan = build_plan(con, *args)
        finally:
            con.close()
        if a.confirm is not None:
            _check_confirmed(plan, a.confirm)
            return _apply(db, args, a.confirm, now, out)
        _describe(plan, out)
        out("Nothing was written. If every value matches the statement, stop the desk and run the same line with:")
        out(f"  --confirm={plan.token}")
        return 0
    except Refused as exc:
        out(f"Refused: {exc}")
        return 2
    except (backup.BackupError, lease.LeaseLost) as exc:
        out(f"Stopped before writing: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
