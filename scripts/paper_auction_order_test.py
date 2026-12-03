"""Account-side test (user-authorised 2026-11-14): PAPER ACCOUNT ONLY.

Places at most two orders, 1 share QQQ each, and records whether each is accepted or rejected:
  phase "open":  MOO  = BUY 1, orderType MKT, tif OPG        (allowed 04:00 - 09:27:30 ET)
  phase "close": MOC  = SELL residual (if long 1 from the MOO fill), else BUY 1 then cancel right
                 after the order status shows accepted/rejected (no position is opened)
                                                             (allowed 15:00 - 15:40 ET)
  phase "reconcile": read-only; lists fills, open orders and the QQQ position (after 16:05 ET).
Safety:
  * default is DRY RUN; orders are sent only with --submit;
  * connects only to a paper API port (4002 IB Gateway paper, default; or 7497 TWS paper) AND aborts
    unless every managed account starts with "DU" (IBKR paper)
    AND exactly one managed account;
  * aborts if a QQQ position or an open order with our orderRef already exists before phase open;
  * never sends market orders, never more than 1 share, never retries a rejected order;
  * the 09:24:58 snapshot test is NOT part of this script (user deferred it).
Account ids are masked in logs and output.
"""

from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit  # noqa: E402

NY = ZoneInfo("America/New_York")
# Paper-only API ports: 4002 = IB Gateway paper (default since 2026-11-26, user decision: TWS locks
# itself when idle, Gateway does not), 7497 = TWS paper. Live ports 4001 / 7496 are never allowed.
PAPER_PORTS = (4002, 7497)
PORT = 4002
CLIENT_ID = 917
REF = "S3-PAPER-AUCTION-TEST"
WINDOWS = {
    "open": (dt.time(4, 0), dt.time(9, 27, 30)),
    "close": (dt.time(15, 0), dt.time(15, 40)),
    "reconcile": (dt.time(16, 5), dt.time(19, 55)),
    # user-approved 2026-11-16: "close --early" may send the MOC SELL of the MOO residual earlier
    # in the day (user may be offline at 15:00 ET). Only with a long-1 position; never the BUY path.
    "close_early": (dt.time(9, 35), dt.time(15, 40)),
}


def mask(acct: str) -> str:
    return acct[:2] + "*" * max(0, len(acct) - 4) + acct[-2:]


def full_session_today(now: dt.datetime) -> bool:
    """True only if today is an XNYS session with a normal 16:00 close (no holiday, no early close)."""
    import exchange_calendars as xcals
    import pandas as pd

    cal = xcals.get_calendar("XNYS")
    day = pd.Timestamp(now.date())
    if not cal.is_session(day):
        return False
    close_ny = cal.session_close(day).tz_convert("America/New_York")
    return close_ny.time() == dt.time(16, 0)


def in_window(phase: str, now: dt.datetime) -> bool:
    lo, hi = WINDOWS[phase]
    return now.weekday() < 5 and lo <= now.time() <= hi and full_session_today(now)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["open", "close", "reconcile"])
    ap.add_argument("--submit", action="store_true", help="actually send orders (paper only)")
    ap.add_argument(
        "--early", action="store_true", help="close phase only: allow MOC SELL 1 from 09:35 ET (needs long 1)"
    )
    ap.add_argument(
        "--port",
        type=int,
        choices=PAPER_PORTS,
        default=PORT,
        help="4002 = IB Gateway paper, 7497 = TWS paper",
    )
    args = ap.parse_args()
    if args.early and args.phase != "close":
        ap.error("--early is only valid with phase close")
    window_key = "close_early" if args.early else args.phase
    logging.getLogger("ib_async").setLevel(logging.ERROR)  # its warnings print unmasked account ids
    now = dt.datetime.now(NY)

    with audit.run(
        __file__,
        purpose=f"paper auction order test, phase={window_key}, {'SUBMIT' if args.submit else 'DRY_RUN'}",
        date_range=(str(now.date()), str(now.date())),
        symbols=["QQQ"],
        notes="paper account only; 1 share; result = accepted/rejected",
    ) as rec:
        if not in_window(window_key, now):
            rec.result("aborted", f"outside allowed window {WINDOWS[window_key]} ET (now {now:%a %H:%M:%S})")
            print(rec.data["results"]["aborted"])
            raise SystemExit(2)

        from ib_async import IB, Order, Stock  # imported late so --help works without TWS

        ib = IB()
        errors: list[dict] = []
        ib.errorEvent += lambda reqId, code, msg, contract: errors.append(
            {"reqId": reqId, "code": code, "msg": audit.redact(str(msg))}
        )
        rec.result("api_port", args.port)
        ib.connect(
            "127.0.0.1", args.port, clientId=CLIENT_ID, readonly=(args.phase == "reconcile"), timeout=15
        )
        try:
            accts = list(ib.managedAccounts())
            rec.result("managed_accounts_masked", [mask(a) for a in accts])
            if len(accts) != 1 or not accts[0].startswith("DU"):
                rec.result("aborted", "not exactly one paper (DU...) account")
                print("ABORT: connected session is not a single IBKR paper account")
                raise SystemExit(3)
            acct = accts[0]
            qqq = Stock("QQQ", "SMART", "USD", primaryExchange="NASDAQ")
            ib.qualifyContracts(qqq)
            pos = sum(p.position for p in ib.positions(acct) if p.contract.symbol == "QQQ")
            ib.reqAllOpenOrders()  # include orders from TWS / other clients, not only this session
            ib.sleep(1)
            # any open QQQ order (ours or manual) blocks sending
            ours = [t for t in ib.openTrades() if t.contract.symbol == "QQQ"]
            rec.result("qqq_position_before", pos)
            rec.result("open_qqq_orders_before", len(ours))

            if args.phase == "reconcile":
                fills = [
                    {
                        "time": str(f.time),
                        "side": f.execution.side,
                        "shares": f.execution.shares,
                        "orderRef": f.execution.orderRef,
                    }
                    for f in ib.fills()
                    if f.contract.symbol == "QQQ"
                ]
                rec.result("fills_today", fills)
                print(f"position QQQ={pos}; open test orders={len(ours)}; fills={len(fills)}")
                return

            if args.phase == "open":
                if pos != 0 or ours:
                    rec.result("aborted", "pre-existing QQQ position or open test order")
                    print("ABORT: QQQ position or open test order already exists")
                    raise SystemExit(4)
                order = Order(
                    action="BUY",
                    totalQuantity=1,
                    orderType="MKT",
                    tif="OPG",
                    account=acct,
                    orderRef=REF,
                    transmit=True,
                )
                label, cancel_after = "MOO_BUY_1", False
            else:
                if pos not in (0, 1) or ours:
                    rec.result("aborted", f"unexpected state: position={pos}, open test orders={len(ours)}")
                    print("ABORT: unexpected position/open orders; nothing sent")
                    raise SystemExit(5)
                if args.early and pos != 1:
                    rec.result("aborted", f"--early needs a long-1 QQQ position (position={pos})")
                    print("ABORT: --early only sells the MOO residual; position is not 1; nothing sent")
                    raise SystemExit(6)
                side = "SELL" if pos == 1 else "BUY"
                order = Order(
                    action=side,
                    totalQuantity=1,
                    orderType="MOC",
                    tif="DAY",
                    account=acct,
                    orderRef=REF,
                    transmit=True,
                )
                label, cancel_after = f"MOC_{side}_1", pos == 0

            rec.result(
                "order_planned",
                {
                    "label": label,
                    "action": order.action,
                    "qty": 1,
                    "type": order.orderType,
                    "tif": order.tif,
                    "route": "SMART",
                },
            )
            if not args.submit:
                print(f"DRY RUN: would send {label} (1 share QQQ, {order.orderType}/{order.tif}) to paper")
                return

            trade = ib.placeOrder(qqq, order)
            t0 = time.time()
            while time.time() - t0 < 20 and trade.orderStatus.status in ("PendingSubmit", "ApiPending", ""):
                ib.sleep(0.5)
            ib.sleep(2)
            status = trade.orderStatus.status
            order_errors = [e for e in errors if e["reqId"] == trade.order.orderId]
            accepted = status in ("PreSubmitted", "Submitted", "Filled")
            rec.result(f"{label}_status", status)
            rec.result(f"{label}_accepted", accepted)
            rec.result(f"{label}_errors", order_errors)
            rec.result(
                f"{label}_log",
                [
                    {"time": str(e.time), "status": e.status, "message": e.message, "errorCode": e.errorCode}
                    for e in trade.log
                ],
            )
            print(f"{label}: status={status}, accepted={accepted}, errors={order_errors}")
            if cancel_after and accepted and status != "Filled":
                ib.cancelOrder(trade.order)
                t1 = time.time()
                while time.time() - t1 < 20 and trade.orderStatus.status not in ("Cancelled", "Filled"):
                    ib.sleep(0.5)
                rec.result(f"{label}_after_cancel", trade.orderStatus.status)
                print(f"{label}: cancel requested -> {trade.orderStatus.status}")
        finally:
            ib.disconnect()


if __name__ == "__main__":
    main()
