"""IBKR PAPER account only: read holdings/market data, submit paper orders, and reconcile fills.

Hard guards (each one refuses, it never falls back):
* host 127.0.0.1 and port 4002 (IB Gateway paper) only; any other port raises before connecting;
* every managed account must be a paper account (id starts with "DU"), checked after connecting;
* PaperExecutor additionally requires the managed account to match the configured paper account;
* snapshots & market data use a read-only API connection; only PaperExecutor submission/cancel opens a writable one;
* submission stops if the kill-switch file data/desk/STOP_ORDERS exists;
* intraday news orders are marketable LMT/DAY (never MOO, never extended hours by default);
* post-close K-line orders are MKT/OPG;
* disconnect after placeOrder marks PENDING_RECONCILE and reconciles before any further action.
Account ids are masked in everything this module returns or logs.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import math
import threading
import uuid
from collections.abc import Callable, Mapping
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from event_desk import authz, calendar, data_freshness, lease, ledger, order_state, practice, release_guard, settings
from event_desk import commission as commission_mod
from event_desk.market_data import IntradayBarsResult, Quote

logger = logging.getLogger(__name__)

HOST = "127.0.0.1"
PAPER_PORT = 4002
ALLOWED_PORTS = (PAPER_PORT,)
CLIENT_ID_READ = 731
CLIENT_ID_TRADE = 732
CLIENT_ID_NAV = 733  # read-only ETF NAV stream: own id and own lock, so it never blocks or collides with 731 / 732
NAV_CONNECT_TIMEOUT_SECONDS = 5
MAX_ORDERS_PER_RUN = 8
KILL_SWITCH = settings.DATA / "STOP_ORDERS"
LEDGER = settings.DATA / "orders.jsonl"
BASELINE = settings.DATA / "paper_baseline.json"
SUMMARY_TAGS = (
    "NetLiquidation",
    "TotalCashValue",
    "AvailableFunds",
    "BuyingPower",
    "GrossPositionValue",
    "RealizedPnL",
    "UnrealizedPnL",
)
SUBSCRIPTION_ERROR_CODES = {354, 10089, 10090, 10167, 10168, 162, 10197}
READONLY_ERROR_CODES = {321}
# ETF NAV via generic ticks (TWS API tick types): 576 -> NAV bid/ask (94/95), 577 -> NAV last (96),
# 578 -> NAV close / prior close (92/93). ib_async maps them to Ticker.etfNav* (wrapper.py PRICE_TICK_MAP).
NAV_GENERIC_TICKS = "576,577,578"
NAV_WAIT_SECONDS = 2.0
NAV_WAIT_MAX_SECONDS = 3.0
NAV_POLL_STEP_SECONDS = 0.25
_NAV_ATTRS = (
    ("nav_last", "etfNavLast"),
    ("nav_bid", "etfNavBid"),
    ("nav_ask", "etfNavAsk"),
    ("nav_close", "etfNavClose"),
    ("nav_prior_close", "etfNavPriorClose"),
)


class BrokerError(RuntimeError):
    pass


class ReadOnlyGatewayError(BrokerError):
    pass


class UnknownOrderStateError(BrokerError):
    pass


def mask(account: str) -> str:
    return account[:2] + "*" * max(0, len(account) - 5) + account[-3:] if len(account) > 5 else "***"


def dec(x) -> Decimal:
    return Decimal(str(x))


DEFAULT_BARS_TIMEOUT_SECONDS = 10.0


def clamp_bars_timeout(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return DEFAULT_BARS_TIMEOUT_SECONDS
    return min(60.0, max(3.0, v))


def bars_timeout_seconds(cfg: dict | None) -> float:
    """[ibkr_bars] request_timeout_seconds (default 10; clamped to 3-60)."""
    return clamp_bars_timeout(((cfg or {}).get("ibkr_bars") or {}).get("request_timeout_seconds", DEFAULT_BARS_TIMEOUT_SECONDS))


def check_port(port: int) -> None:
    if port not in ALLOWED_PORTS:
        raise BrokerError(f"port {port} refused: desk connects only to the IB Gateway paper port {PAPER_PORT}")


def check_paper_accounts(accounts: list[str], expected_account: str | None = None) -> str:
    """Return the single paper account, or raise if non-DU, multiple, or mismatched."""
    accounts = [a.strip() for a in accounts if a and a.strip()]
    if not accounts:
        raise BrokerError("the gateway reported no managed account")
    bad = [mask(a) for a in accounts if not a.startswith("DU")]
    if bad:
        raise BrokerError(f"refused: not a paper account ({', '.join(bad)}); desk works with paper accounts (DU...) only")
    if len(accounts) != 1:
        raise BrokerError(f"refused: {len(accounts)} accounts on this login; desk expects exactly one paper account")
    acct = accounts[0]
    if expected_account is not None:
        exp = expected_account.strip()
        if not exp:
            raise BrokerError("configured paper_account is missing (set DESK_PAPER_ACCOUNT or execution.paper_account)")
        if not exp.startswith("DU"):
            raise BrokerError(f"refused: configured paper_account {mask(exp)} does not start with DU")
        if acct != exp:
            raise BrokerError(f"refused: connected account {mask(acct)} does not match configured paper account {mask(exp)}")
    return acct


def _default_factory():
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    from ib_async import IB  # imported late: the rest of desk runs without the gateway or the library

    return IB()


def connect(
    port: int, client_id: int, readonly: bool, ib_factory=None, expected_account: str | None = None, timeout: float = 15
):
    check_port(port)
    ib = (ib_factory or _default_factory)()
    try:
        ib.connect(HOST, port, clientId=client_id, readonly=readonly, timeout=timeout)
    except Exception as exc:
        raise BrokerError(f"cannot reach IB Gateway paper on {HOST}:{port} ({type(exc).__name__}). Start it and log in.") from None
    try:
        acct = check_paper_accounts(list(ib.managedAccounts()), expected_account=expected_account)
    except BrokerError:
        ib.disconnect()
        raise
    return ib, acct


def _open_orders(ib) -> list[dict]:
    out = []
    for t in ib.openTrades():
        lmt = getattr(t.order, "lmtPrice", None)
        out.append(
            {
                "symbol": t.contract.symbol,
                "action": t.order.action,
                "quantity": str(dec(t.order.totalQuantity)),
                "type": f"{t.order.orderType}/{t.order.tif}",
                "limit_price": str(dec(lmt)) if lmt not in (None, "", 0, float("inf")) else None,
                "status": t.orderStatus.status,
                "order_ref": getattr(t.order, "orderRef", "") or "",
                "order_id": getattr(t.order, "orderId", None),
            }
        )
    return out


# ib_async OrderStatus.DoneStates plus Rejected: such an order can no longer fill. openTrades() never lists an Inactive
# order (ib_async 2.1.0 DoneStates includes Inactive), so an Inactive broker order is not counted as working; any other
# status listed (unknown ones included) counts as working: conservative on doubt.
_DONE_BROKER_STATUSES = {"Filled", "Cancelled", "ApiCancelled", "Rejected"}


def _read_all_open_trades(ib) -> list:
    """Every open trade of the session, orders placed by other clients or by hand in TWS included: the same read as
    reconcile (reqAllOpenOrders, then openTrades). Raises on anything unreadable; the caller decides (fail closed).
    Never ib.trades(): it also holds the session's completed orders, and openTrades() drops Inactive ones (Phase 3
    section G withdrawn; an Inactive broker order is not counted as working, same as Phase 2)."""
    if hasattr(ib, "reqAllOpenOrders"):
        ib.reqAllOpenOrders()
        ib.sleep(0.2)
    return list(ib.openTrades())


# ---------------------------------------------------------------- Phase 3: BUY gates shared by risk.py and the submit gate

EXIT_INCIDENT_BUY_CODE = "EXIT_INCIDENT_OPEN"
NEW_POSITION_CUTOFF_CODE = "NEW_POSITION_CUTOFF"


def exit_incident_buy_refusal(store, symbol) -> str | None:
    """Phase 3 section B: a refusal message while a non-RESOLVED exit incident exists for the symbol's CURRENT open
    epoch (store.buy_blocking_incident; an incident of a closed epoch never blocks), else None. An unreadable incident
    table refuses (fail closed). For BUY only: callers never call this for a SELL."""
    sym = str(symbol or "").strip().upper()
    try:
        inc = store.buy_blocking_incident(sym)
    except Exception as exc:
        return f"{EXIT_INCIDENT_BUY_CODE}: 出場事件無法讀取 ({type(exc).__name__})，{sym} 買單拒絕 (fail closed)"
    if not inc:
        return None
    return (
        f"{EXIT_INCIDENT_BUY_CODE}: {sym} 持倉期 {inc.get('epoch_id') or '(未知)'} 有未結出場事件 "
        f"{inc.get('incident_id')} ({inc.get('state')})，同方向買單拒絕"
    )


def new_position_cutoff_refusal(cfg, now_utc: dt.datetime) -> str | None:
    """Phase 3 section E: a refusal message when now_utc is inside [regular close - new_position_cutoff_minutes,
    regular close) of its NY session (calendar.new_position_cutoff, half days included), else None. An invalid config
    value or a calendar that cannot answer refuses (fail closed). For BUY only: callers never call this for a SELL."""
    try:
        minutes = settings.new_position_cutoff_minutes(cfg)
    except ValueError as exc:
        return f"{NEW_POSITION_CUTOFF_CODE}: 設定無效 ({exc})，買單拒絕"
    try:
        res = calendar.new_position_cutoff(now_utc, minutes)
    except Exception as exc:
        return f"{NEW_POSITION_CUTOFF_CODE}: 交易日曆無法判斷 ({type(exc).__name__})，買單拒絕"
    if not res.in_cutoff:
        return None
    if res.close_utc is None or res.cutoff_utc is None:
        return f"{NEW_POSITION_CUTOFF_CODE}: {res.reason}，買單拒絕 (fail closed)"
    close_ny = res.close_utc.astimezone(settings.NY).strftime("%H:%M")
    cut_ny = res.cutoff_utc.astimezone(settings.NY).strftime("%H:%M")
    return f"{NEW_POSITION_CUTOFF_CODE}: 收盤 {close_ny} ET 前 {minutes} 分鐘 (自 {cut_ny} ET 起) 不開新倉，買單拒絕"


def _open_trade_remaining(trade) -> Decimal:
    """Remaining quantity of a broker open order: orderStatus.remaining when it is a positive number, else
    totalQuantity minus filled, else totalQuantity. Raises when none of them is a finite number (caller: fail closed)."""
    st = getattr(trade, "orderStatus", None)
    rem = getattr(st, "remaining", None)
    try:
        r = dec(rem)
        if r.is_finite() and r > 0:
            return r
    except (ArithmeticError, TypeError, ValueError):
        pass
    total = dec(getattr(trade.order, "totalQuantity", None))
    if not total.is_finite() or total <= 0:
        raise BrokerError("open order quantity unreadable")
    try:
        left = total - dec(getattr(st, "filled", None))
        if left.is_finite() and left > 0:
            return left
    except (ArithmeticError, TypeError, ValueError):
        pass
    return total


def _extract_account_values(ib, acct: str) -> tuple[dict[str, Decimal], dict]:
    """Extract SUMMARY_TAGS in USD. Converts non-USD base currency (e.g. IBHK HKD) using IBKR FX rate."""
    by_tag: dict[str, dict[str, Decimal]] = {}
    for v in ib.accountSummary(acct):
        if v.tag not in SUMMARY_TAGS:
            continue
        try:
            val = dec(v.value)
        except ArithmeticError:
            continue
        ccy = str(getattr(v, "currency", "") or "").upper()
        by_tag.setdefault(v.tag, {})[ccy] = val

    usd_values: dict[str, Decimal] = {}
    native_ccy: str | None = None
    native_values: dict[str, Decimal] = {}

    for tag, ccy_map in by_tag.items():
        if "USD" in ccy_map:
            usd_values[tag] = ccy_map["USD"]
        elif "BASE" in ccy_map:
            usd_values[tag] = ccy_map["BASE"]
        elif "" in ccy_map:
            usd_values[tag] = ccy_map[""]
        elif ccy_map:
            ccy, val = next(iter(ccy_map.items()))
            native_ccy = native_ccy or ccy
            native_values[tag] = val

    if usd_values and not native_values:
        return usd_values, {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}}

    if native_values and native_ccy:
        fx_rate: Decimal | None = None
        if hasattr(ib, "accountValues"):
            for av in ib.accountValues(acct):
                if (
                    getattr(av, "tag", "") in ("$LEDGER-ExchangeRate", "ExchangeRate")
                    and str(getattr(av, "currency", "")).upper() == "USD"
                ):
                    try:
                        rate = dec(av.value)
                        if rate > 0:
                            fx_rate = rate
                            break
                    except ArithmeticError:
                        continue
        if fx_rate is None or fx_rate <= 0:
            raise BrokerError(
                f"帳戶基準幣別為 {native_ccy}，但無法取得 USD 匯率 ($LEDGER-ExchangeRate)，拒絕未換算數值"
            )
        converted = dict(usd_values)
        for tag, val in native_values.items():
            converted[tag] = (val / fx_rate).quantize(Decimal("0.01"))
        return converted, {
            "base_currency": native_ccy,
            "fx_base_per_usd": str(fx_rate),
            "native_values": {k: str(v) for k, v in native_values.items()},
        }

    return {}, {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}}


def snapshot(port: int = PAPER_PORT, ib_factory=None, expected_account: str | None = None) -> dict:
    """Positions, account values (USD) and open orders, over a read-only connection."""
    ib, acct = connect(port, CLIENT_ID_READ, True, ib_factory, expected_account=expected_account)
    try:
        positions = []
        for p in ib.positions(acct):
            qty = dec(p.position)
            if qty == 0:
                continue
            positions.append(
                {
                    "symbol": p.contract.symbol,
                    "sec_type": p.contract.secType,
                    "currency": p.contract.currency,
                    "quantity": qty,
                    "avg_cost": dec(p.avgCost),
                }
            )
        values, ccy_info = _extract_account_values(ib, acct)
        missing = [t for t in ("NetLiquidation", "TotalCashValue", "AvailableFunds") if t not in values]
        if missing:
            raise BrokerError("account summary is missing " + ", ".join(missing))
        return {
            "source": "ibkr_paper",
            "account": mask(acct),
            "port": port,
            "taken_utc": settings.utcnow().isoformat(timespec="seconds"),
            "connection_status": "CONNECTED",
            "readonly_only": False,
            "currency_info": ccy_info,
            "positions": positions,
            "values": values,
            "open_orders": _open_orders(ib),
        }
    finally:
        ib.disconnect()


def holdings_rows(snap: dict) -> list[dict]:
    """Same row shape as holdings.csv, so book.value_holdings can mark them."""
    rows = [{"symbol": "CASH", "quantity": snap["values"]["TotalCashValue"], "avg_cost": None, "note": "IBKR paper TotalCashValue"}]
    for p in snap["positions"]:
        note = f"IBKR paper {p['sec_type']} {p['currency']}"
        rows.append({"symbol": p["symbol"], "quantity": p["quantity"], "avg_cost": p["avg_cost"], "note": note})
    return rows


def check_drawdown(snap: dict, max_drawdown_pct: int, path=None) -> dict:
    """Refuse new orders once net liquidation is max_drawdown_pct below the first value desk saw.
    The baseline is written once; delete the file by hand to reset it."""
    path = Path(path or BASELINE)
    nlv = dec(snap["values"]["NetLiquidation"])
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"net_liquidation": str(nlv), "taken_utc": snap.get("taken_utc")}), encoding="utf-8")
        return {"baseline": str(nlv), "current": str(nlv), "drawdown_pct": "0.00", "stopped": False}
    base = Decimal(json.loads(path.read_text(encoding="utf-8"))["net_liquidation"])
    dd_pct = ((base - nlv) / base * Decimal(100)).quantize(Decimal("0.01")) if base > 0 else Decimal("0.00")
    if base > 0 and nlv < base * (1 - Decimal(max_drawdown_pct) / 100):
        raise BrokerError(f"drawdown stop: net liquidation {nlv} is more than {max_drawdown_pct}% below the baseline {base}; no order sent")
    return {"baseline": str(base), "current": str(nlv), "drawdown_pct": str(dd_pct), "stopped": False}


def is_drawdown_halted(snap: dict | None, max_drawdown_pct: int, path: Path | None = None) -> tuple[bool | None, str]:
    """Read-only drawdown check for pre-submit verification. Returns (halted, message); halted=None means unknown (fail closed)."""
    if not snap:
        return None, "missing account snapshot for drawdown re-check"
    vals = snap.get("values") or {}
    if "NetLiquidation" not in vals:
        return None, "account snapshot missing NetLiquidation"
    try:
        nlv = dec(vals["NetLiquidation"])
    except Exception:
        return None, "unreadable NetLiquidation in snapshot"
    if nlv <= 0:
        return None, f"non-positive NetLiquidation ({nlv})"
    p = Path(path or BASELINE)
    if not p.exists():
        return False, ""
    try:
        base = Decimal(str(json.loads(p.read_text(encoding="utf-8"))["net_liquidation"]))
    except Exception as exc:
        return None, f"unreadable drawdown baseline ({exc})"
    if base > 0 and nlv < base * (1 - Decimal(max_drawdown_pct) / 100):
        return True, (
            f"drawdown stop: net liquidation {nlv} is more than {max_drawdown_pct}% below the baseline {base}; no order sent"
        )
    return False, ""


def plan_orders(
    decisions: list[dict],
    snap: dict,
    last_close: dict[str, Decimal],
    universe: set[str],
    max_total_pct: int,
    max_symbol_pct: int = 25,
) -> tuple[list[dict], list[str]]:
    """Turn validated model decisions into whole-share orders. Pure: no connection.

    BUY: notional = NetLiquidation x size_pct, shares = floor(notional / last close), and the fund's
         value after the order (held + new) stays within NetLiquidation x max_symbol_pct.
         The sum of BUY notional is capped by min(AvailableFunds, NetLiquidation x max_total_pct).
    SELL: closes the whole long position. HOLD: no order. Shorting is never planned.
    A symbol that already has an open order gets no new order.
    """
    nlv, avail = snap["values"]["NetLiquidation"], snap["values"]["AvailableFunds"]
    budget = min(avail, nlv * Decimal(max_total_pct) / 100)
    held = {p["symbol"]: p["quantity"] for p in snap["positions"] if p["sec_type"] == "STK"}
    busy = {o["symbol"] for o in snap["open_orders"]}
    orders, skipped, spent = [], [], Decimal(0)
    if nlv <= 0:
        return [], ["NetLiquidation is not positive: no orders"]
    for d in decisions:
        sym, act = d["symbol"], d["action"]
        if act == "HOLD":
            continue
        if sym in busy:
            skipped.append(f"{act} {sym}: an order for it is already open")
            continue
        if act == "SELL":
            qty = held.get(sym, Decimal(0))
            if qty <= 0:
                skipped.append(f"SELL {sym}: no long position to close")
                continue
            orders.append({"symbol": sym, "action": "SELL", "quantity": int(qty), "ref_price": None, "notional": None})
            continue
        if sym not in universe:
            skipped.append(f"BUY {sym}: outside the universe")
            continue
        px = last_close.get(sym)
        if px is None or px <= 0:
            skipped.append(f"BUY {sym}: no usable last close")
            continue
        size = Decimal(str(d["size_pct"]))
        room = nlv * Decimal(max_symbol_pct) / 100 - max(held.get(sym, Decimal(0)), Decimal(0)) * px
        notional = min(nlv * size / 100, budget - spent, room)
        qty = (notional / px).to_integral_value(rounding=ROUND_DOWN)
        if qty < 1:
            skipped.append(f"BUY {sym}: size rounds to 0 shares (budget left USD {(budget - spent).quantize(Decimal('0.01'))})")
            continue
        cost = qty * px
        spent += cost
        orders.append({"symbol": sym, "action": "BUY", "quantity": int(qty), "ref_price": str(px), "notional": str(cost.quantize(Decimal("0.01")))})
    if len(orders) > MAX_ORDERS_PER_RUN:
        skipped += [f"{o['action']} {o['symbol']}: over the {MAX_ORDERS_PER_RUN}-orders-per-run cap" for o in orders[MAX_ORDERS_PER_RUN:]]
        orders = orders[:MAX_ORDERS_PER_RUN]
    return orders, skipped


def ledger_refs() -> set[str]:
    if not LEDGER.exists():
        return set()
    return {json.loads(x)["order_ref"] for x in LEDGER.read_text(encoding="utf-8").splitlines() if x.strip()}


def _record(row: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with open(LEDGER, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _place_order(ib, contract, order):
    """Single call site for ib.placeOrder across the entire desk package."""
    return ib.placeOrder(contract, order)


# ---- Phase 2: execution ids, coverage, broker positions (pure helpers) ----

EXECUTION_LOOKBACK_MINUTES_DEFAULT = 30
INCOMPLETE_RUNS_BEFORE_LOCK_DEFAULT = 4
CANCEL_RESEND_SECONDS_DEFAULT = 60
# ib_async's cancelOrder sets "Cancelled" LOCALLY (no broker message) when the trade was Inactive or PendingSubmit
# (ib.py:833-838), so a Cancelled read right after cancelOrder is never taken as the broker's confirmation.
CANCEL_REASON_EXPIRED = "CANCEL_AFTER_EXPIRED"

# UNVERIFIED broker format (see order_state.split_exec_id, shared with store.py's schema v2 repair): only the shape
# "0000e0d5.6578a2b1.01.01" is split into base / revision; any other id is its own base, revision 0 (a correction then
# shows up as an extra execution, which the position check turns into RECONCILIATION_REQUIRED).
split_exec_id = order_state.split_exec_id


def completed_filled_qty(order) -> int | None:
    """The broker's filled quantity on a completed-order record (ib_async decoder.completedOrder puts it in
    Order.filledQuantity; wrapper.completedOrder leaves OrderStatus.filled at its 0.0 default, so that field is never
    used). ib_async's unset value is sys.float_info.max: anything not a finite whole number >= 0 below 1e15 is None."""
    raw = getattr(order, "filledQuantity", None)
    if raw is None or isinstance(raw, bool):
        return None
    try:
        q = Decimal(str(raw))
    except (ArithmeticError, TypeError, ValueError):
        return None
    if not q.is_finite() or q < 0 or q >= Decimal("1e15") or q != q.to_integral_value():
        return None
    return int(q)


def execution_reach_start(read_utc: dt.datetime, lookback_minutes: int) -> dt.datetime:
    """Earliest time one execution read is ASSUMED to cover completely (UNVERIFIED broker reach): the later of
    read_utc - lookback_minutes and the start of read_utc's New York calendar day."""
    read = read_utc.astimezone(dt.timezone.utc)
    ny_day_start = dt.datetime.combine(read.astimezone(settings.NY).date(), dt.time(0), tzinfo=settings.NY)
    return max(read - dt.timedelta(minutes=max(1, int(lookback_minutes))), ny_day_start.astimezone(dt.timezone.utc))


def coverage_since(prev: Mapping | None, reach_start: dt.datetime) -> dt.datetime:
    """Start of continuous execution coverage after a complete read reaching back to reach_start: the previous start
    is kept only while the previous watermark is not older than reach_start (same rule as
    DeskStore.advance_execution_coverage)."""
    if isinstance(prev, Mapping) and prev.get("since_utc") and prev.get("watermark_utc"):
        try:
            prev_since = settings.parse_utc(prev["since_utc"])
            prev_wm = settings.parse_utc(prev["watermark_utc"])
        except (TypeError, ValueError):
            return reach_start
        if prev_wm >= reach_start:
            return min(prev_since, reach_start)
    return reach_start


def order_has_execution_coverage(since_utc: dt.datetime | None, order_row: Mapping) -> bool:
    """True when executions were read completely and continuously from before the order existed (created_utc is
    never later than the send). Unparseable or missing times: False (fail closed)."""
    if since_utc is None:
        return False
    try:
        created = settings.parse_utc(order_row.get("created_utc"))
    except (TypeError, ValueError):
        return False
    return since_utc <= created


def broker_positions(ib, acct: str) -> dict[str, Decimal]:
    """Symbol -> signed STK position of `acct` from ib.positions. Raises on anything unreadable (caller: no coverage)."""
    try:
        rows = list(ib.positions(acct))
    except TypeError:
        rows = list(ib.positions())
    out: dict[str, Decimal] = {}
    for p in rows:
        p_acct = getattr(p, "account", None)
        if p_acct not in (None, "", acct):
            continue
        contract = p.contract
        if str(getattr(contract, "secType", "STK") or "STK") != "STK":
            continue
        qty = dec(p.position)
        if not qty.is_finite():
            raise BrokerError(f"non-finite position for {contract.symbol}")
        sym = str(contract.symbol).upper()
        out[sym] = out.get(sym, Decimal(0)) + qty
    return out


def _merge_fills(fills: list) -> list:
    """One Fill per execId; a fill whose commission report arrived (non-blank execId) wins."""
    by_id: dict[str, object] = {}
    order: list[str] = []
    for fl in fills:
        ex_id = str(getattr(getattr(fl, "execution", None), "execId", "") or "")
        if not ex_id:
            continue
        if ex_id not in by_id:
            order.append(ex_id)
            by_id[ex_id] = fl
            continue
        cr = getattr(fl, "commissionReport", None)
        if str(getattr(cr, "execId", "") or "").strip():
            by_id[ex_id] = fl
    return [by_id[k] for k in order]


def _jsonable(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


def _attach_error_collector(ib) -> list[dict]:
    errors: list[dict] = []
    if hasattr(ib, "errorEvent"):
        try:
            ib.errorEvent += lambda reqId, code, msg, contract=None: errors.append(
                {"reqId": reqId, "code": int(code), "msg": str(msg)}
            )
        except Exception:
            pass
    return errors


def _finite_pos_str(val) -> str | None:
    """str(Decimal) of a finite value > 0, else None (ib_async uses NaN for unset and -1 for an empty price)."""
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f) or f <= 0:
        return None
    return str(dec(val))


def _nav_values(ticker) -> dict:
    return {key: _finite_pos_str(getattr(ticker, attr, None)) for key, attr in _NAV_ATTRS}


def _has_readonly_error(errors: list[dict], log_msgs: list[str]) -> bool:
    if any(e.get("code") in READONLY_ERROR_CODES for e in errors):
        return True
    combined = " ".join([*(e.get("msg", "") for e in errors), *log_msgs]).lower()
    return "read-only" in combined or "readonly" in combined


def _is_readonly_text(msg) -> bool:
    s = str(msg or "").lower()
    return "read-only" in s or "readonly" in s


# Broker statuses that mean the order is NOT working at the broker (no fill possible from it).
_NOT_WORKING_BROKER_STATUSES = {"Inactive", "Cancelled", "ApiCancelled", "Rejected"}


def _readonly_rejection_of_this_order(trade, order_id, errors: list[dict], log_msgs: list[str]) -> bool:
    """After placeOrder: True only on read-only evidence tied to THIS order. The error collector is connection-wide,
    so an error counts only when its reqId equals this order's orderId (None / 0 / negative never match); the trade's
    own log counts too. In both cases the trade's own status must show it is not working and it must have no fills.
    Anything else is doubt: the caller leaves the row PENDING_RECONCILE for reconcile to decide from the broker."""
    try:
        oid = int(order_id)
    except (TypeError, ValueError):
        oid = 0
    own_error = oid > 0 and any(
        _safe_int(e.get("reqId")) == oid and (e.get("code") in READONLY_ERROR_CODES or _is_readonly_text(e.get("msg")))
        for e in errors
    )
    own_log = any(_is_readonly_text(m) for m in log_msgs)
    raw_status = str(getattr(getattr(trade, "orderStatus", None), "status", "") or "").strip()
    has_fills = bool(getattr(trade, "fills", None) or [])
    return (own_error or own_log) and raw_status in _NOT_WORKING_BROKER_STATUSES and not has_fills


def _safe_int(val) -> int | None:
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def submit(orders: list[dict], decision_id: str, port: int = PAPER_PORT, ib_factory=None, wait=2.0) -> list[dict]:
    """Legacy batch MKT/OPG submitter is disabled (Phase 1 P0 hardening).

    All broker submissions must go through ``PaperExecutor.submit_order`` with a verified
    ``authz.AuthorizedTradeIntent``. Legacy ``run`` and ``step`` remain log-only.
    """
    raise BrokerError(
        "legacy batch MKT/OPG submitter is disabled (Phase 1 P0 hardening); legacy run/step are log_only"
    )


class PaperExecutor:
    """Isolated paper-only executor & read-only market/account observer for IBKR Gateway port 4002."""

    def __init__(
        self,
        *,
        port: int = PAPER_PORT,
        expected_account: str = "",
        ib_factory=None,
        clock=settings.utcnow,
        kill_switch_path: Path | None = None,
        baseline_path: Path | None = None,
        max_drawdown_pct: int | None = None,
        cfg: Mapping | None = None,
        cfg_getter: Callable[[], Mapping] | None = None,
        lease_checker: Callable[[dt.datetime], None] | None = None,
        wait_seconds: float = 1.5,
        bars_timeout_seconds: float = DEFAULT_BARS_TIMEOUT_SECONDS,
    ):
        self.bars_timeout_seconds = clamp_bars_timeout(bars_timeout_seconds)
        self.port = int(port)
        self.expected_account = (expected_account or "").strip()
        self.ib_factory = ib_factory
        self.clock = clock
        self.kill_switch_path = kill_switch_path or KILL_SWITCH
        self.baseline_path = baseline_path or BASELINE
        self._cfg = cfg
        self._cfg_getter = cfg_getter
        if max_drawdown_pct is not None:
            self.max_drawdown_pct = int(max_drawdown_pct)
        elif isinstance(cfg, Mapping):
            self.max_drawdown_pct = int((cfg.get("execution") or {}).get("max_drawdown_pct", 30))
        else:
            self.max_drawdown_pct = 30
        self.lease_checker = lease_checker
        self.lease_generation_getter: Callable[[], int | None] | None = None  # set by the worker / reconcile CLI
        self.wait_seconds = wait_seconds
        self._lock = threading.RLock()
        self._nav_lock = threading.Lock()  # fetch_etf_nav only (client 733); never held together with _lock

    def _current_cfg(self) -> Mapping:
        if self._cfg_getter is not None:
            return self._cfg_getter()
        if self._cfg is not None:
            return self._cfg
        return settings.load()

    def _now_iso(self) -> str:
        return self.clock().astimezone(dt.timezone.utc).isoformat(timespec="seconds")

    def fetch_snapshot(self, probe_writable: bool = False) -> dict:
        with self._lock:
            return self._fetch_snapshot_unlocked(probe_writable=probe_writable)

    def _fetch_snapshot_unlocked(self, probe_writable: bool = False) -> dict:
        """Fetch read-only holdings snapshot; optionally inspect whether Gateway permits writable client."""
        try:
            check_port(self.port)
            ib, acct = connect(self.port, CLIENT_ID_READ, True, self.ib_factory)
        except BrokerError as exc:
            return {
                "source": "unavailable",
                "account": mask(self.expected_account) if self.expected_account else "",
                "port": self.port,
                "taken_utc": self._now_iso(),
                "connection_status": "DISCONNECTED",
                "readonly_only": True,
                "connection_note": str(exc),
                "values": {},
                "positions": [],
                "open_orders": [],
            }
        try:
            positions = []
            for p in ib.positions(acct):
                qty = dec(p.position)
                if qty == 0:
                    continue
                positions.append(
                    {
                        "symbol": p.contract.symbol,
                        "sec_type": p.contract.secType,
                        "currency": p.contract.currency,
                        "quantity": qty,
                        "avg_cost": dec(p.avgCost),
                    }
                )
            fx_err = ""
            ccy_info = {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}}
            try:
                values, ccy_info = _extract_account_values(ib, acct)
            except BrokerError as exc:
                values = {}
                fx_err = str(exc)
            open_orders = _open_orders(ib)
        finally:
            ib.disconnect()

        acct_mismatch = ""
        if fx_err:
            acct_mismatch = fx_err
        elif self.expected_account and acct != self.expected_account:
            acct_mismatch = f"連線帳號 {mask(acct)} 與設定帳號 {mask(self.expected_account)} 不符，禁止送單"
        elif not self.expected_account:
            acct_mismatch = "尚未設定 DESK_PAPER_ACCOUNT / execution.paper_account，僅提供唯讀檢視"

        readonly_only = bool(fx_err)
        conn_status = "CONNECTED"
        conn_note = acct_mismatch

        if probe_writable and not acct_mismatch:
            try:
                ib_w, _ = connect(self.port, CLIENT_ID_TRADE, False, self.ib_factory, expected_account=self.expected_account)
                if getattr(ib_w, "readonly_api", False):
                    readonly_only = True
                    conn_status = "CONNECTED_READONLY_ONLY"
                    conn_note = "缺少具送單權限的 paper 連線（IB Gateway 處於唯讀模式）；不自動解除唯讀保護"
                ib_w.disconnect()
            except ReadOnlyGatewayError as exc:
                readonly_only = True
                conn_status = "CONNECTED_READONLY_ONLY"
                conn_note = str(exc)
            except BrokerError:
                pass

        return {
            "source": "ibkr_paper",
            "account": mask(acct),
            "account_exact": acct,
            "port": self.port,
            "taken_utc": self._now_iso(),
            "connection_status": conn_status,
            "readonly_only": readonly_only,
            "connection_note": conn_note,
            "currency_info": ccy_info,
            "values": values,
            "positions": positions,
            "open_orders": open_orders,
        }

    def fetch_quote(self, symbol: str) -> Quote:
        with self._lock:
            return self._fetch_quote_unlocked(symbol)

    def _fetch_quote_unlocked(self, symbol: str) -> Quote:
        """Fetch live top-of-book quote from IBKR paper Gateway over read-only connection."""
        sym = release_guard.assert_allowed(symbol, context="ibkr.fetch_quote")
        try:
            ib, _ = connect(self.port, CLIENT_ID_READ, True, self.ib_factory)
        except BrokerError as exc:
            return Quote(sym, None, None, None, None, "ibkr_paper", True, False, str(exc))
        errors = _attach_error_collector(ib)
        try:
            from ib_async import Stock

            contract = Stock(sym, "SMART", "USD")
            if not ib.qualifyContracts(contract):
                return Quote(sym, None, None, None, None, "ibkr_paper", True, False, f"無法驗證合約 {sym}")
            ticker = ib.reqMktData(contract, "", True, False)
            ib.sleep(min(1.0, self.wait_seconds))
            if any(e["code"] in SUBSCRIPTION_ERROR_CODES for e in errors):
                msg = "; ".join(e["msg"] for e in errors if e["code"] in SUBSCRIPTION_ERROR_CODES)
                return Quote(sym, None, None, None, None, "ibkr_paper", True, False, f"無即時報價訂閱權限: {msg}")
            bid = getattr(ticker, "bid", None)
            ask = getattr(ticker, "ask", None)
            last = getattr(ticker, "last", None)
            mdt = getattr(ticker, "marketDataType", 1)
            delayed = mdt in (3, 4)

            def _finite_pos(val) -> bool:
                if val is None or isinstance(val, bool):
                    return False
                try:
                    f = float(val)
                except (TypeError, ValueError):
                    return False
                return math.isfinite(f) and f > 0

            if not _finite_pos(bid) or not _finite_pos(ask):
                return Quote(sym, None, None, None, None, "ibkr_paper", True, False, "無有效買賣報價 (bid/ask 缺失或非有限值)，不以昨收代替")
            last_dec = dec(last) if _finite_pos(last) else None
            bid_sz = getattr(ticker, "bidSize", None)
            ask_sz = getattr(ticker, "askSize", None)
            return Quote(
                symbol=sym,
                bid=dec(bid),
                ask=dec(ask),
                last=last_dec,
                quote_utc=self.clock(),
                source="ibkr_paper",
                is_delayed=delayed,
                available=not delayed,
                unavailable_reason="僅有延遲報價，不允許用於盤中自動送單" if delayed else "",
                bid_size=dec(bid_sz) if _finite_pos(bid_sz) else None,
                ask_size=dec(ask_sz) if _finite_pos(ask_sz) else None,
                # BUY gate only; default None (not 1) so a missing type is UNKNOWN, never LIVE
                freshness=data_freshness.from_ib_market_data_type(getattr(ticker, "marketDataType", None)),
            )
        except Exception as exc:
            return Quote(sym, None, None, None, None, "ibkr_paper", True, False, f"報價讀取失敗: {exc}")
        finally:
            ib.disconnect()

    def fetch_etf_nav(self, symbol: str, wait_seconds: float = NAV_WAIT_SECONDS) -> dict:
        with self._nav_lock:  # not self._lock: a NAV stream must never delay submit_order / reconcile / quotes
            return self._fetch_etf_nav_unlocked(symbol, wait_seconds=wait_seconds)

    def _fetch_etf_nav_unlocked(self, symbol: str, wait_seconds: float = NAV_WAIT_SECONDS) -> dict:
        """Read-only ETF NAV over a short streaming subscription (generic ticks 576/577/578; snapshots cannot carry them).

        Market data only, read-only connection, no order path. The subscription holds a market-data line, so it is
        cancelled in `finally` whenever reqMktData was called, then the connection closes. Values are str(Decimal).
        No permission or no NAV ticks within the wait -> available False with the reason; never raises.
        """
        sym = release_guard.assert_allowed(symbol, context="ibkr.fetch_etf_nav")
        out: dict = {
            "symbol": sym,
            "available": False,
            **{key: None for key, _ in _NAV_ATTRS},
            "bid": None,
            "ask": None,
            "is_delayed": False,
            "freshness": data_freshness.Freshness.UNKNOWN.value,
            "nav_utc": None,
            "source": "ibkr_paper",
            "reason": "",
        }
        try:
            wait = float(wait_seconds)
        except (TypeError, ValueError):
            wait = NAV_WAIT_SECONDS
        wait = min(max(wait if math.isfinite(wait) else NAV_WAIT_SECONDS, 0.0), NAV_WAIT_MAX_SECONDS)
        try:
            ib, _ = connect(self.port, CLIENT_ID_NAV, True, self.ib_factory, timeout=NAV_CONNECT_TIMEOUT_SECONDS)
        except BrokerError as exc:
            return {**out, "reason": str(exc)}
        errors = _attach_error_collector(ib)
        contract = None
        requested = False
        try:
            from ib_async import Stock

            contract = Stock(sym, "SMART", "USD")
            if not ib.qualifyContracts(contract):
                return {**out, "reason": f"無法驗證合約 {sym}"}
            requested = True  # set first: if reqMktData fails half-way, finally still cancels
            ticker = ib.reqMktData(contract, NAV_GENERIC_TICKS, False, False)
            vals = _nav_values(ticker)
            for _ in range(max(1, math.ceil(wait / NAV_POLL_STEP_SECONDS))):
                ib.sleep(min(NAV_POLL_STEP_SECONDS, wait))
                vals = _nav_values(ticker)
                if vals["nav_last"] is not None or (vals["nav_bid"] is not None and vals["nav_ask"] is not None):
                    break
            res = {
                **out,
                **vals,
                "bid": _finite_pos_str(getattr(ticker, "bid", None)),
                "ask": _finite_pos_str(getattr(ticker, "ask", None)),
                "is_delayed": getattr(ticker, "marketDataType", 1) in (3, 4),
                "freshness": data_freshness.from_ib_market_data_type(getattr(ticker, "marketDataType", None)).value,
            }
            if any(v is not None for v in vals.values()):
                res["available"] = True
                res["nav_utc"] = self.clock().astimezone(dt.timezone.utc).isoformat(timespec="seconds")
                if vals["nav_last"] is None and (vals["nav_bid"] is None or vals["nav_ask"] is None):
                    res["reason"] = "僅收到 NAV 收盤值，無盤中 NAV"
                return res
            errs = [e for e in errors if not 2100 <= e.get("code", 0) < 2200]  # 21xx = data-farm status notices
            msg = "; ".join(f"{e['code']}: {e['msg'][:80]}" for e in errs[:3])
            if any(e["code"] in SUBSCRIPTION_ERROR_CODES for e in errs):
                res["reason"] = f"無 ETF NAV 行情權限: {msg}"
            elif errs:
                res["reason"] = f"未收到 ETF NAV 報價 ({msg})"
            else:
                res["reason"] = f"{wait:.1f}s 內未收到 ETF NAV 報價 (generic ticks {NAV_GENERIC_TICKS})；可能無訂閱或非交易時段"
            return res
        except Exception as exc:
            return {**out, "reason": f"ETF NAV 讀取失敗: {type(exc).__name__}"}
        finally:
            if requested and contract is not None:
                try:
                    ib.cancelMktData(contract)
                except Exception:
                    pass
            try:
                ib.disconnect()
            except Exception:
                pass

    def fetch_timeframe_bars(self, symbol: str, timeframe: str = "1m") -> IntradayBarsResult:
        with self._lock:
            return self._fetch_timeframe_bars_unlocked(symbol, timeframe=timeframe)

    def _fetch_timeframe_bars_unlocked(self, symbol: str, timeframe: str = "1m") -> IntradayBarsResult:
        """Fetch 1m, 5m, or 1h historical bars over read-only connection."""
        sym = release_guard.assert_allowed(symbol, context="ibkr.fetch_timeframe_bars")
        tf = timeframe.lower()
        specs = {
            "1m": ("1 D", "1 min"),
            "5m": ("5 D", "5 mins"),
            "1h": ("20 D", "1 hour"),
        }
        if tf not in specs:
            return IntradayBarsResult(sym, tf, False, True, "ibkr_paper", "America/New_York", self._now_iso(), f"不支援的週期 {tf}", [])
        duration, bar_size = specs[tf]
        res = self.fetch_intraday_bars(sym, duration=duration, bar_size=bar_size)
        return IntradayBarsResult(
            res.symbol,
            tf,
            res.available,
            res.delayed,
            res.source,
            res.timezone,
            res.updated_utc,
            res.reason,
            res.bars,
        )

    def fetch_intraday_bars(self, symbol: str, duration: str = "1 D", bar_size: str = "1 min") -> IntradayBarsResult:
        with self._lock:
            return self._fetch_intraday_bars_unlocked(symbol, duration=duration, bar_size=bar_size)

    def _fetch_intraday_bars_unlocked(self, symbol: str, duration: str = "1 D", bar_size: str = "1 min") -> IntradayBarsResult:
        """Fetch 1-minute historical bars over read-only connection; clearly reports permission issues."""
        sym = release_guard.assert_allowed(symbol, context="ibkr.fetch_intraday_bars")
        now_s = self._now_iso()
        try:
            ib, _ = connect(self.port, CLIENT_ID_READ, True, self.ib_factory)
        except BrokerError as exc:
            return IntradayBarsResult(sym, "1m", False, True, "ibkr_paper", "America/New_York", now_s, str(exc), [])
        errors = _attach_error_collector(ib)
        try:
            from ib_async import Stock

            contract = Stock(sym, "SMART", "USD")
            if not ib.qualifyContracts(contract):
                return IntradayBarsResult(sym, "1m", False, True, "ibkr_paper", "America/New_York", now_s, f"無法驗證合約 {sym}", [])
            raw_bars = ib.reqHistoricalData(
                contract,
                endDateTime="",
                durationStr=duration,
                barSizeSetting=bar_size,
                whatToShow="TRADES",
                useRTH=True,
                formatDate=2,
                timeout=self.bars_timeout_seconds,
            )
            if any(e["code"] in SUBSCRIPTION_ERROR_CODES for e in errors) or not raw_bars:
                err_txt = "; ".join(e["msg"] for e in errors) or (
                    f"IBKR historical request timed out after {self.bars_timeout_seconds:g} s (no bars returned)"
                )
                return IntradayBarsResult(
                    sym,
                    "1m",
                    False,
                    True,
                    "ibkr_paper",
                    "America/New_York",
                    now_s,
                    f"盤中 1 分 K 不可用：{err_txt}；保留日 K，不以日線合成盤中行情",
                    [],
                )
            bars = []
            for b in raw_bars:
                dt_val = b.date
                if isinstance(dt_val, dt.datetime):
                    b_utc = dt_val.astimezone(dt.timezone.utc) if dt_val.tzinfo else dt_val.replace(tzinfo=dt.timezone.utc)
                    b_iso = b_utc.isoformat(timespec="seconds")
                else:
                    b_iso = str(dt_val)
                bars.append(
                    {
                        "bar_utc": b_iso,
                        "open": str(dec(b.open)),
                        "high": str(dec(b.high)),
                        "low": str(dec(b.low)),
                        "close": str(dec(b.close)),
                        "volume": str(dec(b.volume)),
                    }
                )
            return IntradayBarsResult(sym, "1m", True, False, "ibkr_paper", "America/New_York", now_s, "", bars)
        except Exception as exc:
            return IntradayBarsResult(
                sym,
                "1m",
                False,
                True,
                "ibkr_paper",
                "America/New_York",
                now_s,
                f"盤中 1 分 K 取得失敗 ({exc})；保留日 K",
                [],
            )
        finally:
            ib.disconnect()

    def submit_lock(self) -> threading.RLock:
        """The lock every submit holds from its first fence to the end of placeOrder; recovery and shutdown take it too."""
        return self._lock

    def submit_order(self, intent: authz.AuthorizedTradeIntent, store) -> dict:
        if not isinstance(intent, authz.AuthorizedTradeIntent):
            raise authz.AuthorizationError(
                "NOT_ISSUED",
                "PaperExecutor.submit_order only accepts a verified authz.AuthorizedTradeIntent",
            )
        with self._lock:
            return self._submit_order_unlocked(intent, store)

    def _drawdown_state_for_submit(self, store, order_row: Mapping | None) -> tuple[bool | None, str]:
        snap = store.latest_holdings_snapshot() if store is not None else None
        if snap is not None and snap.get("source") == "ibkr_paper":
            return is_drawdown_halted(snap, self.max_drawdown_pct, path=self.baseline_path)
        if snap is None and store is not None and isinstance(order_row, Mapping) and order_row.get("risk_id"):
            rk = store.get_risk_check(str(order_row["risk_id"]))
            acct_snap = (rk or {}).get("account_snapshot")
            if isinstance(acct_snap, Mapping) and "NetLiquidation" in acct_snap:
                return is_drawdown_halted({"values": acct_snap}, self.max_drawdown_pct, path=self.baseline_path)
        return is_drawdown_halted(snap, self.max_drawdown_pct, path=self.baseline_path)

    def _check_lease(self, now: dt.datetime) -> None:
        """Fail closed: no lease checker means no submission (never skip the fence)."""
        if self.lease_checker is None:
            raise lease.LeaseLost("no worker lease checker configured: submission refused (fail closed)")
        self.lease_checker(now)

    def _verify_intent_now(self, intent: authz.AuthorizedTradeIntent, store, now: dt.datetime):
        """Full authz.verify_for_submit with a fresh order row, kill-switch, drawdown and config read.

        Returns (order_row, AuthorizationError or None, drawdown message)."""
        order_row = store.get_order(intent.order_ref)
        kill_active = self.kill_switch_path.exists()
        dd_halted, dd_msg = self._drawdown_state_for_submit(store, order_row)
        cfg_hash = authz.compute_config_hash(self._current_cfg())
        try:
            # Phase 3: the symbol's epoch token now (None when unreadable: a BUY with a known token is then refused)
            cur_epoch = str(store.current_epoch_token(intent.symbol) or "") or None
        except Exception:
            logger.exception("epoch token of %s unreadable at the submit gate", intent.symbol)
            cur_epoch = None
        try:
            authz.verify_for_submit(
                intent,
                now_utc=now,
                kill_switch_active=kill_active,
                drawdown_halted=dd_halted,
                current_config_hash=cfg_hash,
                order_row=order_row,
                require_row_binding=True,
                current_position_epoch=cur_epoch,
            )
        except authz.AuthorizationError as exc:
            return order_row, exc, dd_msg
        return order_row, None, dd_msg

    def _submit_order_unlocked(self, intent: authz.AuthorizedTradeIntent, store) -> dict:
        """Submit one verified AuthorizedTradeIntent to IBKR paper port 4002. Handles disconnect & read-only errors."""
        if not isinstance(intent, authz.AuthorizedTradeIntent):
            raise authz.AuthorizationError(
                "NOT_ISSUED",
                "PaperExecutor.submit_order only accepts a verified authz.AuthorizedTradeIntent",
            )
        release_guard.assert_allowed(intent.symbol, context="ibkr.submit_order")
        ref = intent.order_ref
        now = self.clock()

        self._check_lease(now)

        order_row, auth_exc, dd_msg = self._verify_intent_now(intent, store, now)
        if auth_exc is not None:
            exc = auth_exc
            hard_reject_codes = {
                "NOT_ISSUED",
                "SOURCE_NOT_AUTHORIZING",
                "REPLAY_ORDER",
                "BUY_MARKET_ON_OPEN_FORBIDDEN",
                "ORDER_SHAPE_NOT_ALLOWED",
                "ORDER_ROW_MISMATCH",
            }
            if exc.code == "KILL_SWITCH":
                msg = f"停止開關已啟動 ({self.kill_switch_path.name})：送單前攔截 ({exc.code})"
            elif exc.code == "DRAWDOWN_HALT" and dd_msg:
                msg = f"{exc.code}: {dd_msg}"
            else:
                msg = f"{exc.code}: {exc.message}"
            if isinstance(order_row, Mapping) and order_row.get("status") == "PENDING_SEND" and exc.code not in hard_reject_codes:
                new_status = "EXPIRED" if exc.code == "EXPIRED" else "BLOCKED"
                store.update_order_state(ref, status=new_status, completed_utc=self._now_iso(), messages=[msg])
                return store.get_order(ref) or {**intent.to_record(), "status": new_status, "messages": [msg]}
            raise exc

        lock_msg = self._lock_refusal_before_connect(intent, store) or self._phase3_buy_refusal(intent, store, now)
        if lock_msg is not None:
            return self._refuse_for_lock(intent, store, lock_msg)

        try:
            check_port(self.port)
            if not self.expected_account or not self.expected_account.startswith("DU"):
                raise BrokerError("未設定合法 DU 開頭 paper 帳號 (DESK_PAPER_ACCOUNT / execution.paper_account)")
            ib, acct = connect(self.port, CLIENT_ID_TRADE, False, self.ib_factory, expected_account=self.expected_account)
        except BrokerError as exc:
            store.update_order_state(ref, status="BLOCKED", completed_utc=self._now_iso(), messages=[str(exc)])
            return store.get_order(ref) or {**intent.to_record(), "status": "BLOCKED", "messages": [str(exc)]}
        except Exception as exc:  # e.g. managedAccounts() raising a socket error: nothing was transmitted
            self._release_unsent_row(ref, exc, store)
            raise

        errors = _attach_error_collector(ib)
        placed_called = False
        broker_has_ref = False  # set once the broker reports this order_ref (open order or fill): never BLOCK it then
        try:
            if getattr(ib, "readonly_api", False):
                msg = "缺少具送單權限的 paper 連線（IB Gateway 處於唯讀模式）；不解除唯讀保護"
                store.update_order_state(ref, status="BLOCKED", completed_utc=self._now_iso(), messages=[msg])
                return store.get_order(ref) or {**intent.to_record(), "status": "BLOCKED", "messages": [msg]}

            # Re-check openTrades & fills before calling placeOrder (idempotency across restarts)
            for t in ib.openTrades():
                if (getattr(t.order, "orderRef", "") or "") == ref:
                    broker_has_ref = True
                    self._apply_ib_status(
                        store,
                        ref,
                        t.orderStatus.status,
                        now_s=self._now_iso(),
                        broker_order_id=getattr(t.order, "orderId", None),
                        messages=["reconciled existing open order before submit"],
                    )
                    self._mark_uncertain_if_unsent(store, ref, f"broker lists this ref with status {t.orderStatus.status!r}")
                    return store.get_order(ref) or intent.to_record()

            for f in ib.fills():
                if (getattr(f.execution, "orderRef", "") or "") == ref:
                    broker_has_ref = True
                    self._record_ib_fill(store, ref, f, self._now_iso())
                    self._mark_uncertain_if_unsent(store, ref, "broker reports an execution for this ref")
                    return store.get_order(ref) or intent.to_record()

            from ib_async import Order, Stock

            contract = Stock(intent.symbol, "SMART", "USD")
            if not ib.qualifyContracts(contract):
                msg = f"無法驗證合約 {intent.symbol}"
                store.update_order_state(ref, status="REJECTED", completed_utc=self._now_iso(), messages=[msg])
                return store.get_order(ref) or intent.to_record()

            # Final pre-transmit fence right before placeOrder: lease, then the full verify_for_submit again with a fresh
            # clock, kill switch, drawdown and order row (connect/qualifyContracts can take 15 s+).
            self._check_lease(self.clock())
            fin_row, fin_exc, fin_dd = self._verify_intent_now(intent, store, self.clock())
            if fin_exc is not None:
                if fin_exc.code == "KILL_SWITCH":
                    msg = f"停止開關已啟動 ({self.kill_switch_path.name})：送單前最後攔截"
                elif fin_exc.code == "DRAWDOWN_HALT" and fin_dd:
                    msg = f"{fin_exc.code}: {fin_dd}（送單前最後攔截）"
                else:
                    msg = f"{fin_exc.code}: {fin_exc.message}（送單前最後攔截）"
                if isinstance(fin_row, Mapping) and fin_row.get("status") == "PENDING_SEND":
                    # terminal BLOCKED releases the reservation like every other blocked order
                    store.update_order_state(ref, status="BLOCKED", completed_utc=self._now_iso(), messages=[msg])
                # a row no longer PENDING_SEND (recovered, reconciled) is left exactly as it is
                return store.get_order(ref) or {**intent.to_record(), "status": "BLOCKED", "messages": [msg]}

            # RECONCILIATION_REQUIRED, re-read right before placeOrder (independent of risk.py)
            lock_msg = self._lock_refusal_final(intent, store, ib, acct) or self._phase3_buy_refusal(intent, store, self.clock())
            if lock_msg is not None:
                return self._refuse_for_lock(intent, store, lock_msg)

            order_kwargs = dict(
                action=intent.action,
                totalQuantity=int(intent.quantity),
                orderType=intent.order_type,
                tif=intent.tif,
                orderRef=ref,
                account=acct,
                transmit=True,
                outsideRth=False,
            )
            if intent.order_type == "LMT":
                if intent.limit_price is None:
                    raise BrokerError("intraday LMT order missing limit_price")
                order_kwargs["lmtPrice"] = float(intent.limit_price)

            order = Order(**order_kwargs)
            sent_ts = self._now_iso()
            placed_called = True
            trade = _place_order(ib, contract, order)
            ib.sleep(self.wait_seconds)

            log_msgs = [e.message for e in getattr(trade, "log", []) if getattr(e, "message", "")]
            if _has_readonly_error(errors, log_msgs):
                # placeOrder was called: BLOCKED (terminal, reservation released) only on evidence tied to THIS order.
                placed_order_id = getattr(getattr(trade, "order", None), "orderId", None) or getattr(order, "orderId", None)
                if _readonly_rejection_of_this_order(trade, placed_order_id, errors, log_msgs):
                    msg = "缺少具送單權限的 paper 連線（IB Gateway 處於唯讀模式）；不解除唯讀保護"
                    store.update_order_state(
                        ref,
                        status="BLOCKED",
                        broker_order_id=placed_order_id,
                        sent_utc=sent_ts,
                        completed_utc=self._now_iso(),
                        messages=[msg],
                    )
                    return store.get_order(ref) or intent.to_record()
                msg = (
                    "送單後收到無法確認屬於本單的唯讀/321 訊息；標記待核對（保留預留），由對帳依券商狀態決定，不重送"
                )
                store.update_order_state(
                    ref,
                    status="PENDING_RECONCILE",
                    broker_order_id=placed_order_id,
                    sent_utc=sent_ts,
                    messages=[msg, *[*log_msgs, *(str(e.get("msg", "")) for e in errors)][:4]],
                )
                return store.get_order(ref) or {**intent.to_record(), "status": "PENDING_RECONCILE", "messages": [msg]}

            raw_status = trade.orderStatus.status
            ack_ts = self._now_iso()
            all_msgs = [*log_msgs, *(e["msg"] for e in errors)][:5]
            store.update_order_state(
                ref,
                broker_order_id=getattr(trade.order, "orderId", None),
                sent_utc=sent_ts,
                broker_ack_utc=ack_ts,
                messages=all_msgs,
            )
            # immediate fills first (commission classified), then the broker status through order_state
            for fl in getattr(trade, "fills", []) or []:
                self._record_ib_fill(store, ref, fl, ack_ts)
            self._apply_ib_status(store, ref, raw_status, now_s=ack_ts)
            self._mark_uncertain_if_unsent(store, ref, f"broker status {raw_status!r} after placeOrder does not confirm a working order")

            return store.get_order(ref) or intent.to_record()
        except Exception as exc:
            if placed_called or broker_has_ref:
                msg = f"送單後連線中斷/狀態不明 ({type(exc).__name__}: {exc})；標記待核對，不盲目重送"
                store.update_order_state(
                    ref,
                    status="PENDING_RECONCILE",
                    sent_utc=self._now_iso(),
                    messages=[msg],
                )
                return store.get_order(ref) or {**intent.to_record(), "status": "PENDING_RECONCILE", "messages": [msg]}
            if not isinstance(exc, (authz.AuthorizationError, lease.LeaseLost)):
                self._release_unsent_row(ref, exc, store)
            raise
        finally:
            try:
                ib.disconnect()
            except Exception:
                pass

    def _release_unsent_row(self, ref: str, exc: BaseException, store) -> None:
        """placeOrder was never called, so nothing reached the broker: a PENDING_SEND row would keep its shares/cash
        reserved until its authorization expires (hours for an overnight SELL MKT/OPG) and could block a later stop-loss.
        End it BLOCKED (terminal, reservation released) like every other order blocked before send. Runs under
        self._lock (the submit lock). Any other status is left exactly as it is."""
        msg = f"送單前錯誤，未送出 ({type(exc).__name__}: {exc})；標記 BLOCKED 並釋放預留"
        try:
            row = store.get_order(ref)
            if isinstance(row, Mapping) and row.get("status") == "PENDING_SEND":
                store.update_order_state(ref, status="BLOCKED", completed_utc=self._now_iso(), messages=[msg])
        except Exception:  # the row then stays PENDING_SEND (startup recovery handles it); the original error is re-raised
            logger.exception("could not mark %s BLOCKED after a pre-transmit error", ref)

    def _lease_ok_for_cancel(self, ref: str) -> bool:
        """With a lease checker configured (the worker, and the reconcile CLI which takes the lease for the command), a
        cancel is a broker write and needs the live lease. Without one nothing changes."""
        if self.lease_checker is None:
            return True
        try:
            self.lease_checker(self.clock())
        except Exception as exc:  # LeaseLost or the lease row cannot be read: no broker write
            logger.warning("worker lease check failed (%s: %s): cancel of %s skipped, order left as is", type(exc).__name__, exc, ref)
            return False
        return True

    # ---------------------------------------------------------------- Phase 2: status, fills, lock gate

    def _apply_ib_status(self, store, ref: str, raw_status, *, now_s: str, **fields):
        """Apply one ib_async order status through order_state (the only status mapping). Extra fields (broker ids,
        times, messages) are written in the same update. Returns the TransitionResult (None when the row is missing)."""
        cur = store.get_order(ref)
        if cur is None:
            return None
        res = order_state.apply_broker_event(
            cur["status"],
            int(cur.get("filled_qty") or 0),
            int(cur.get("quantity") or 0),
            order_state.BrokerEvent(order_state.EV_BROKER_STATUS, broker_status=str(raw_status or "").strip()),
        )
        kw = dict(fields)
        if res.legal and res.new_status != cur["status"]:
            kw["status"] = res.new_status
            if order_state.is_terminal(res.new_status):
                kw.setdefault("completed_utc", now_s)
                kw["terminal_confirmed_utc"] = now_s
        if kw:
            store.update_order_state(ref, **kw)
        return res

    def _mark_uncertain_if_unsent(self, store, ref: str, why: str) -> None:
        """The broker knows this order (it was placed, or it lists the ref) but its status did not move the row out of
        PENDING_SEND (held / unknown status): PENDING_SEND would read as never sent, so mark it PENDING_RECONCILE."""
        row = store.get_order(ref)
        if row is not None and row.get("status") == order_state.PENDING_SEND:
            store.update_order_state(
                ref,
                status=order_state.PENDING_RECONCILE,
                messages=[*(row.get("messages") or []), f"{why}; reconcile decides from the broker, never re-sent"],
            )

    def _record_ib_fill(self, store, ref: str, fl, fallback_utc) -> dict:
        """Record one ib_async Fill on `ref`: execution id split into base / revision, commission classified with
        commission.py (a blank default CommissionReport is UNAVAILABLE and stored as NULL, never 0.0)."""
        ex = fl.execution
        exec_id = str(getattr(ex, "execId", "") or "").strip()
        out = {"inserted": False, "commission_updated": False, "anomaly": None, "exec_id": exec_id}
        if not exec_id:
            out["anomaly"] = "EXEC_ID_MISSING"
            return out
        try:
            shares, price = dec(ex.shares), dec(ex.price)
        except (ArithmeticError, TypeError, ValueError):
            out["anomaly"] = "BAD_EXECUTION_VALUES"
            return out
        if not (shares.is_finite() and price.is_finite()) or shares <= 0 or shares != shares.to_integral_value() or price <= 0:
            out["anomaly"] = "BAD_EXECUTION_VALUES"  # a bust / negative or fractional execution is never netted silently
            return out
        row = store.get_order(ref)
        sym = getattr(getattr(fl, "contract", None), "symbol", None)
        if row is not None and sym and str(sym).upper() != str(row.get("symbol") or "").upper():
            out["anomaly"] = "EXECUTION_SYMBOL_MISMATCH"
            return out
        side = str(getattr(ex, "side", "") or "").upper()
        if row is not None and side in ("BOT", "SLD") and {"BOT": "BUY", "SLD": "SELL"}[side] != row.get("action"):
            out["anomaly"] = "EXECUTION_SIDE_MISMATCH"
            return out
        cr = getattr(fl, "commissionReport", None)
        if cr is None:
            c_status, amount = commission_mod.UNAVAILABLE, None
        else:
            c_status, amount = commission_mod.classify_report(
                getattr(cr, "execId", None), getattr(cr, "commission", None), getattr(cr, "currency", None), fill_exec_id=exec_id
            )
        base, rev = split_exec_id(exec_id)
        res = store.record_fill_ex(
            fill_id=exec_id,
            order_ref=ref,
            filled_qty=int(shares),
            fill_price=price,
            fill_utc=getattr(fl, "time", None) or fallback_utc,
            commission=str(amount) if amount is not None else None,
            commission_status=c_status,
            exchange=str(getattr(ex, "exchange", "") or ""),
            broker_exec_id=base,
            exec_revision=rev,
        )
        out.update(inserted=res.get("inserted"), commission_updated=res.get("commission_updated"), anomaly=res.get("anomaly"))
        return out

    def _lock_set(self, store) -> bool:
        try:
            return bool(store.reconciliation_required())
        except Exception:
            logger.exception("reconciliation lock unreadable: treated as set (fail closed)")
            return True

    def _lock_refusal_before_connect(self, intent: authz.AuthorizedTradeIntent, store) -> str | None:
        if intent.action != "SELL" and self._lock_set(store):
            return "RECONCILIATION_REQUIRED: 對帳未通過，暫停新買單 (new BUY refused until a clean reconcile run)"
        return None

    def _lock_refusal_final(self, intent: authz.AuthorizedTradeIntent, store, ib, acct: str) -> str | None:
        """Right before placeOrder, independent of risk.py: while RECONCILIATION_REQUIRED is set a BUY is refused and
        a SELL is allowed only up to the broker-reported position of the symbol (a short or zero position counts 0)
        minus the other active desk SELLs of the symbol and minus every other working SELL the broker lists for this
        account and symbol (an order placed by hand in TWS included; a desk order listed at the broker is counted once,
        matched on orderRef). The desk position implied by the recorded fills is not part of the cap: an exit for shares
        the account really holds is never blocked by the lock, and the cap can never oversell. A broker position, the
        active desk SELL rows or the broker open orders that cannot be read refuse the SELL: fail closed. Read only:
        nothing is placed, modified or cancelled here. An authorized intent is never resized: over the cap it is
        refused.

        Cap inputs exactly as Phase 2 (cee5a6b): another active desk SELL row counts at the desk's remaining quantity
        (remaining_qty of the row), and a broker open order whose orderRef is one of those rows (or this intent) is
        skipped before its quantity is read, so it can neither raise the count nor refuse the SELL. Only broker open
        SELLs without an active desk row count as external. The broker list is reqAllOpenOrders + openTrades(), the
        same read as reconcile: an Inactive order is not listed, so it never counts. Limit: a desk SELL whose quantity
        was raised by hand in TWS still counts at the desk's remaining quantity."""
        if not self._lock_set(store):
            return None
        if intent.action != "SELL":
            return "RECONCILIATION_REQUIRED: 對帳未通過，暫停新買單 (new BUY refused until a clean reconcile run)"
        sym = str(intent.symbol).upper()
        try:
            broker_qty = broker_positions(ib, acct).get(sym, Decimal(0))
        except Exception as exc:
            return f"RECONCILIATION_REQUIRED: broker position unreadable ({type(exc).__name__}); SELL refused"
        try:
            other_rows = [
                o
                for o in store.list_orders(statuses=tuple(sorted(order_state.ACTIVE_STATUSES)), symbol=sym, limit=100000)
                if o.get("action") == "SELL" and o.get("order_ref") != intent.order_ref
            ]
            others = sum((Decimal(int(o.get("remaining_qty") or 0)) for o in other_rows), Decimal(0))
        except Exception as exc:
            return f"RECONCILIATION_REQUIRED: active SELL orders unreadable ({type(exc).__name__}); SELL refused"
        counted_refs = {str(o.get("order_ref") or "") for o in other_rows} | {intent.order_ref}
        counted_refs.discard("")
        try:
            external = Decimal(0)
            for t in _read_all_open_trades(ib):
                o = t.order
                if str(getattr(o, "action", "") or "").upper() != "SELL":
                    continue
                if str(getattr(t.contract, "symbol", "") or "").upper() != sym:
                    continue
                if str(getattr(t.contract, "secType", "STK") or "STK") != "STK":
                    continue
                if getattr(o, "account", None) not in (None, "", acct):
                    continue
                if str(getattr(t.orderStatus, "status", "") or "").strip() in _DONE_BROKER_STATUSES:
                    continue
                if (getattr(o, "orderRef", "") or "") in counted_refs:
                    continue
                external += _open_trade_remaining(t)
        except Exception as exc:
            return f"RECONCILIATION_REQUIRED: broker open orders unreadable ({type(exc).__name__}); SELL refused"
        cap = max(broker_qty, Decimal(0)) - others - external
        if Decimal(int(intent.quantity)) > cap:
            return (
                f"RECONCILIATION_REQUIRED: SELL {int(intent.quantity)} {sym} exceeds broker position {broker_qty} - other active "
                f"sells {others} - other broker open sells {external} = {cap}; refused, never oversold"
            )
        return None

    def _phase3_buy_refusal(self, intent: authz.AuthorizedTradeIntent, store, now: dt.datetime) -> str | None:
        """Phase 3 sections B and E at the submit gate, independent of risk.py: a BUY is refused while an exit incident
        of the symbol's current open epoch is open, and inside the new-position cutoff of the session. Both fail closed.
        A SELL returns None before anything is read (exits are never refused here)."""
        if intent.action != "BUY":
            return None
        try:
            cfg = self._current_cfg()
        except Exception as exc:
            return f"{NEW_POSITION_CUTOFF_CODE}: 設定無法讀取 ({type(exc).__name__})，買單拒絕"
        return exit_incident_buy_refusal(store, intent.symbol) or new_position_cutoff_refusal(cfg, now)

    def _refuse_for_lock(self, intent: authz.AuthorizedTradeIntent, store, msg: str) -> dict:
        """Refused before placeOrder: BLOCKED (terminal, reservation released) when still PENDING_SEND."""
        ref = intent.order_ref
        row = store.get_order(ref)
        if row is not None and row.get("status") == order_state.PENDING_SEND:
            store.update_order_state(ref, status=order_state.BLOCKED, completed_utc=self._now_iso(), messages=[msg])
        logger.warning("order %s refused: %s", ref, msg)
        return store.get_order(ref) or {**intent.to_record(), "status": order_state.BLOCKED, "messages": [msg]}

    # ---------------------------------------------------------------- Phase 2: reconcile run

    def _reconcile_settings(self) -> tuple[int, int]:
        try:
            cfg = self._current_cfg()
        except Exception:
            cfg = {}
        rc = (cfg.get("reconcile") if isinstance(cfg, Mapping) else None) or {}
        try:
            lookback = int(rc.get("execution_lookback_minutes", EXECUTION_LOOKBACK_MINUTES_DEFAULT))
        except (TypeError, ValueError):
            lookback = EXECUTION_LOOKBACK_MINUTES_DEFAULT
        try:
            max_incomplete = int(rc.get("incomplete_runs_before_lock", INCOMPLETE_RUNS_BEFORE_LOCK_DEFAULT))
        except (TypeError, ValueError):
            max_incomplete = INCOMPLETE_RUNS_BEFORE_LOCK_DEFAULT
        return min(max(lookback, 1), 720), min(max(max_incomplete, 0), 1000)

    def _cancel_resend_seconds(self) -> int:
        """[reconcile] cancel_resend_seconds (default 60, clamped to 15..3600): how long a desk cancel may stay in
        flight while the broker still works the order before the cancel is sent again."""
        try:
            cfg = self._current_cfg()
        except Exception:
            cfg = {}
        rc = (cfg.get("reconcile") if isinstance(cfg, Mapping) else None) or {}
        try:
            secs = int(rc.get("cancel_resend_seconds", CANCEL_RESEND_SECONDS_DEFAULT))
        except (TypeError, ValueError):
            secs = CANCEL_RESEND_SECONDS_DEFAULT
        return min(max(secs, 15), 3600)

    def _lease_generation(self):
        getter = self.lease_generation_getter
        if getter is None:
            return None
        try:
            return getter()
        except Exception:
            return None

    def reconcile_orders(self, store) -> dict:
        with self._lock:
            return self._reconcile_orders_unlocked(store)

    def _reconcile_orders_unlocked(self, store) -> dict:
        """One reconcile run (schema v2). Read calls only, plus the existing cancel of expired intraday LMT orders;
        never places an order.

        Reads open orders, executions (ib.reqExecutions, required for execution coverage) and positions; records every
        execution of a desk order (terminal rows included, so late fills and late commission reports land); resolves
        active rows through order_state (a row the broker no longer lists ends only with execution coverage back to
        before it was created); compares broker positions with the positions implied by the recorded fills (BROKER
        ledger, unfiltered store data). Writes a reconcile_runs row, moves the execution watermark (full execution
        coverage only) and sets or clears RECONCILIATION_REQUIRED."""
        lookback, max_incomplete = self._reconcile_settings()
        run_id = f"rec_{uuid.uuid4().hex[:16]}"
        started = self.clock()
        now_s = self._now_iso()
        open_orders = store.list_open_or_reconcile_orders()
        summary: dict = {
            "checked": len(open_orders),
            "updated": 0,
            "fills_recorded": 0,
            "cancelled": 0,
            "cancel_requested": 0,
            "cancel_resent": 0,
            "resolved_from_completed": 0,
        }
        if not open_orders:
            summary["status"] = "NO_OPEN_ORDERS"
        flags = {"open_orders_ok": False, "executions_ok": False, "positions_ok": False}
        mismatches: list[dict] = []
        details: dict = {}
        ctx: dict = {}  # run-level reads done on demand (completed orders)
        coverage_update = None
        aborted: Exception | None = None
        try:
            ib, acct = connect(self.port, CLIENT_ID_TRADE, False, self.ib_factory, expected_account=self.expected_account or None)
        except BrokerError as exc:
            ib, acct = None, ""
            summary["error"] = str(exc)
            details["connect_error"] = str(exc)
        if ib is not None:
            try:
                coverage_update = self._reconcile_body(store, ib, acct, open_orders, now_s, lookback, flags, mismatches, details, summary, ctx)
            except Exception as exc:
                aborted = exc
                details["aborted"] = f"{type(exc).__name__}: {exc}"
                for k in flags:
                    flags[k] = False
            finally:
                try:
                    ib.disconnect()
                except Exception:
                    pass
        summary["run_id"] = run_id
        completed_failed = bool(ctx.get("completed_error"))
        if completed_failed:
            # a failed completed-orders read is incomplete coverage, never "not found": the run cannot clear the lock
            details["completed_orders_ok"] = False
        self._finish_reconcile_run(
            store, run_id, started, flags, mismatches, details, summary, coverage_update, max_incomplete, extra_incomplete=completed_failed
        )
        if aborted is not None:
            raise aborted
        return summary

    def _read_executions(self, ib, details: dict, err_key: str) -> tuple[bool, list]:
        """(explicit execution read succeeded, merged fills of reqExecutions + the session cache). ib.fills() is only
        the session cache; an explicit reqExecutions is required for coverage."""
        exec_fills: list = []
        ok = False
        req = getattr(ib, "reqExecutions", None)
        try:
            if req is None:
                raise BrokerError("reqExecutions is not available on this connection")
            exec_fills = list(req() or [])
            ok = True
        except Exception as exc:
            details[err_key] = f"{type(exc).__name__}: {exc}"
        try:
            session_fills = list(ib.fills())
        except Exception as exc:
            session_fills = []
            details["fills_cache_error"] = f"{type(exc).__name__}: {exc}"
        return ok, _merge_fills([*exec_fills, *session_fills])

    def _record_executions(self, store, merged: list, now_s: str, summary: dict, mismatches: list) -> None:
        """Every execution of a desk order (any status) and every desk: execution the desk has no row for (except a trade
        the archived run finished before this database was started, practice.is_archived_execution)."""
        run = store.get_desk_run()
        for fl in merged:
            ref = str(getattr(fl.execution, "orderRef", "") or "")
            if not ref:
                continue
            if store.get_order(ref) is None:
                if practice.is_archived_execution(run, ref, getattr(fl, "time", None)):
                    summary["archived_run_executions"] = summary.get("archived_run_executions", 0) + 1
                elif ref.startswith("desk:"):
                    mismatches.append({"kind": "UNKNOWN_DESK_EXECUTION", "order_ref": ref, "exec_id": str(getattr(fl.execution, "execId", ""))})
                continue
            res = self._record_ib_fill(store, ref, fl, now_s)
            if res.get("inserted"):
                summary["fills_recorded"] += 1
            if res.get("anomaly"):
                mismatches.append({"kind": "EXECUTION_ANOMALY", "order_ref": ref, "exec_id": res.get("exec_id"), "anomaly": res["anomaly"]})

    @staticmethod
    def _read_positions(ib, acct: str) -> dict[str, Decimal]:
        if hasattr(ib, "reqPositions"):
            ib.reqPositions()
        return broker_positions(ib, acct)

    @staticmethod
    def _position_mismatches(store, broker_pos: dict) -> list[dict]:
        """Positions implied by the recorded fills (BROKER ledger, unfiltered) vs the broker, desk symbols only."""
        raw = store.list_fills_raw()
        implied = ledger.implied_positions(ledger.build_broker_ledger(raw))
        symbols = {str(f["symbol"]).upper() for f in raw} | {str(o["symbol"]).upper() for o in store.list_open_or_reconcile_orders()}
        return ledger.compare_positions(implied, broker_pos, sorted(symbols))

    def _recheck_positions(self, store, ib, acct, now_s, summary, mismatches, details, first: list[dict]) -> list[dict]:
        """A fill landing between the execution read and the position read looks like a position mismatch. Read
        executions and positions once more in the same run and compare again; only a mismatch that survives the
        second read is returned. If the second read fails the first mismatch stands (fail closed)."""
        recheck: dict = {"first": _jsonable(first)}
        details["position_recheck"] = recheck
        ok, merged = self._read_executions(ib, recheck, "executions_error")
        if not ok:
            recheck["result"] = "SECOND_READ_FAILED_FIRST_MISMATCH_KEPT"
            return first
        extra: list[dict] = []
        self._record_executions(store, merged, now_s, summary, extra)
        for m in extra:
            if m not in mismatches:
                mismatches.append(m)
        try:
            again = self._read_positions(ib, acct)
        except Exception as exc:
            recheck["positions_error"] = f"{type(exc).__name__}: {exc}"
            recheck["result"] = "SECOND_READ_FAILED_FIRST_MISMATCH_KEPT"
            return first
        second = self._position_mismatches(store, again)
        recheck["result"] = "CONFIRMED" if second else "CLEARED_BY_SECOND_READ"
        recheck["second"] = _jsonable(second)
        return second

    def _reconcile_body(self, store, ib, acct, open_orders, now_s, lookback, flags, mismatches, details, summary, ctx=None):
        ctx = ctx if ctx is not None else {}
        ctx["acct"] = acct
        # 1. open orders
        open_trades: list = []
        try:
            if hasattr(ib, "reqAllOpenOrders"):
                ib.reqAllOpenOrders()
                ib.sleep(0.2)
            open_trades = list(ib.openTrades())
            flags["open_orders_ok"] = True
        except Exception as exc:
            details["open_orders_error"] = f"{type(exc).__name__}: {exc}"
        by_ref = {}
        for t in open_trades:
            r = getattr(t.order, "orderRef", "") or ""
            if r:
                by_ref[r] = t
        # 2. executions: ib.fills() is only the session cache; an explicit reqExecutions is required for coverage
        read_utc = self.clock()
        flags["executions_ok"], merged = self._read_executions(ib, details, "executions_error")
        # 3. positions
        broker_pos: dict[str, Decimal] = {}
        try:
            broker_pos = self._read_positions(ib, acct)
            flags["positions_ok"] = True
        except Exception as exc:
            details["positions_error"] = f"{type(exc).__name__}: {exc}"
        since = None
        reach_start = execution_reach_start(read_utc, lookback)
        if flags["executions_ok"]:
            since = coverage_since(store.get_execution_coverage(), reach_start)
        # 4. every execution of a desk order (any status) and every desk: execution the desk has no row for
        self._record_executions(store, merged, now_s, summary, mismatches)
        # 5. broker orders with the desk: prefix the desk has no row for
        for ref in by_ref:
            if ref.startswith("desk:") and store.get_order(ref) is None:
                mismatches.append({"kind": "UNKNOWN_DESK_ORDER", "order_ref": ref})
        # 6. active rows
        for o in open_orders:
            self._reconcile_one(store, ib, o["order_ref"], by_ref, flags, since, summary, mismatches, ctx, details)
        # 7. positions implied by the recorded fills (BROKER ledger, unfiltered) vs the broker, desk symbols only; a
        # mismatch is recorded only when it survives a second read of executions and positions (F3)
        if flags["positions_ok"] and flags["executions_ok"]:
            pos_mm = self._position_mismatches(store, broker_pos)
            if pos_mm:
                pos_mm = self._recheck_positions(store, ib, acct, now_s, summary, mismatches, details, pos_mm)
            for mm in pos_mm:
                mismatches.append({"kind": "POSITION_MISMATCH", **_jsonable(mm)})
        return {"reach_start": reach_start, "read_utc": read_utc} if flags["executions_ok"] else None

    def _reconcile_one(self, store, ib, ref, by_ref, flags, since, summary, mismatches, ctx=None, details=None) -> None:
        ctx = ctx if ctx is not None else {}
        details = details if details is not None else {}
        cur = store.get_order(ref)
        if cur is None:
            return
        if not order_state.is_active(cur["status"]):
            summary["updated"] += 1  # ended by a fill recorded above
            return
        now_s = self._now_iso()
        trade = by_ref.get(ref) if flags["open_orders_ok"] else None
        if trade is not None:
            self._apply_ib_status(
                store,
                ref,
                trade.orderStatus.status,
                now_s=now_s,
                broker_order_id=getattr(trade.order, "orderId", None),
                broker_ack_utc=cur.get("broker_ack_utc") or now_s,
            )
            summary["updated"] += 1
            self._cancel_if_expired(store, ib, trade, ref, summary)
            self._resend_cancel_if_due(store, ib, trade, ref, summary)
            return
        if not flags["open_orders_ok"] or cur["status"] == order_state.PENDING_SEND:
            return  # no evidence either way / the send may still be in flight (uncertain-order recovery moves it)
        covered = order_has_execution_coverage(since, cur)
        if not covered and self._resolve_from_completed(store, ib, ref, cur, ctx, details, summary, mismatches):
            return
        res = order_state.apply_broker_event(
            cur["status"],
            int(cur.get("filled_qty") or 0),
            int(cur.get("quantity") or 0),
            order_state.BrokerEvent(order_state.EV_NOT_LISTED, full_coverage=covered),
        )
        if res.legal and res.new_status != cur["status"]:
            notes = {
                order_state.RECONCILE_NOT_FOUND: (
                    "reconciled with IBKR: order not found in open orders or executions (full execution coverage); not resent"
                ),
                order_state.FILLED: "not listed by IBKR; fully filled by recorded executions (full execution coverage)",
                order_state.CANCELLED: "not listed by IBKR (full execution coverage): ended with its recorded fills, unfilled remainder released",
            }
            store.update_order_state(
                ref,
                status=res.new_status,
                completed_utc=now_s,
                messages=[*(cur.get("messages") or []), notes.get(res.new_status, res.reason)],
            )
            summary["updated"] += 1
        elif res.needs_reconciliation or not res.legal:
            mismatches.append({"kind": "UNRESOLVED_ACTIVE_ORDER", "order_ref": ref, "status": cur["status"], "reason": res.reason})

    def _completed_orders(self, ib, ctx: dict, details: dict) -> tuple[dict, str | None]:
        """Order ref -> broker completed-order records (ib.reqCompletedOrders, a read), once per run and only when a
        row needs it. A record is evidence only when its account is the connected paper account: a blank account, or
        any other account, is skipped (fail closed). A failed read is (empty, error): never "not found"."""
        if "completed" in ctx:
            return ctx["completed"], ctx.get("completed_error")
        req = getattr(ib, "reqCompletedOrders", None)
        try:
            if req is None:
                raise BrokerError("reqCompletedOrders is not available on this connection")
            records = list(req(False) or [])
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"
            ctx["completed"], ctx["completed_error"] = {}, err
            details["completed_orders_error"] = err
            return {}, err
        acct = str(ctx.get("acct") or "").strip()
        by_ref: dict[str, list] = {}
        for t in records:
            order = getattr(t, "order", None)
            ref = str(getattr(order, "orderRef", "") or "")
            if not ref:
                continue
            rec_acct = str(getattr(order, "account", "") or "").strip()
            if not rec_acct or not acct or rec_acct != acct:
                continue
            by_ref.setdefault(ref, []).append(t)
        ctx["completed"], ctx["completed_error"] = by_ref, None
        details["completed_orders_read"] = len(records)
        return by_ref, None

    def _resolve_from_completed(self, store, ib, ref: str, cur: Mapping, ctx: dict, details: dict, summary: dict, mismatches: list) -> bool:
        """A row the broker no longer lists, without execution coverage back to its creation (e.g. an overnight SELL
        MKT/OPG, or an order live across a restart): end it only on a broker completed-order record for THIS order
        (matched on its desk: orderRef; the desk stores no permId and completed records carry no orderId) whose status
        is a broker terminal status and whose filled quantity equals the recorded fills. Returns True when handled
        (ended, or kept with an UNRESOLVED_ACTIVE_ORDER mismatch); False when there is no usable record (the caller's
        existing rule applies unchanged: the row stays and the lock is set)."""
        by_ref, err = self._completed_orders(ib, ctx, details)
        if err is not None:
            return False
        recs = by_ref.get(ref) or []
        if not recs:
            return False
        # identical repeats of one record (same permId, status and filled quantity) count once
        uniq = {
            (getattr(r.order, "permId", None), str(getattr(r.orderStatus, "status", "") or ""), completed_filled_qty(r.order)): r for r in recs
        }
        filled = int(cur.get("filled_qty") or 0)
        qty = int(cur.get("quantity") or 0)

        def _keep(reason: str, **extra) -> bool:
            mismatches.append({"kind": "UNRESOLVED_ACTIVE_ORDER", "order_ref": ref, "status": cur["status"], "reason": reason, **extra})
            return True

        if len(uniq) != 1:
            return _keep("more than one broker completed-order record for this order ref")
        rec = next(iter(uniq.values()))
        b_status = str(getattr(rec.orderStatus, "status", "") or "").strip()
        b_filled = completed_filled_qty(rec.order)
        info = {"broker_status": b_status, "broker_filled_qty": b_filled, "desk_filled_qty": filled}
        sym = str(getattr(getattr(rec, "contract", None), "symbol", "") or "").upper()
        action = str(getattr(rec.order, "action", "") or "").upper()
        try:
            total = Decimal(str(getattr(rec.order, "totalQuantity", "")))
        except (ArithmeticError, TypeError, ValueError):
            total = None
        if sym != str(cur.get("symbol") or "").upper() or action != str(cur.get("action") or "").upper() or total != Decimal(qty):
            return _keep("broker completed-order record does not match the desk row (symbol, action or quantity)", **info)
        res = order_state.apply_broker_event(
            cur["status"], filled, qty, order_state.BrokerEvent(order_state.EV_BROKER_COMPLETED, broker_status=b_status, broker_filled_qty=b_filled)
        )
        if not (res.legal and res.new_status != cur["status"] and order_state.is_terminal(res.new_status)):
            return _keep(res.reason, **info)
        now_s = self._now_iso()
        ok = store.update_order_state(
            ref,
            status=res.new_status,
            completed_utc=now_s,
            terminal_confirmed_utc=now_s,
            messages=[
                *(cur.get("messages") or []),
                f"reconciled from the broker's completed-order record ({b_status}, filled {b_filled} = recorded {filled}); "
                "unfilled remainder released; not resent",
            ],
        )
        if not ok:
            return _keep("status change refused by the store", **info)
        summary["updated"] += 1
        summary["resolved_from_completed"] += 1
        logger.warning("order %s ended %s from the broker completed-order record (%s, filled %s)", ref, res.new_status, b_status, b_filled)
        return True

    def _send_cancel(self, ib, trade) -> None:
        """The only broker cancel call of the desk package (expiry cancel and its re-send). Callers check the lease and
        record the request first."""
        ib.cancelOrder(trade.order)

    def _resend_cancel_if_due(self, store, ib, trade, ref: str, summary: dict) -> None:
        """A desk expiry cancel can be lost (CANCEL_REQUESTED is written before the cancel is sent and is not
        cancellable again). When the row has been CANCEL_REQUESTED for at least [reconcile] cancel_resend_seconds and
        the broker still lists the order as working in THIS run's open orders, the cancel is sent again through the
        same call site with the same lease check, and cancel_requested_utc is moved to the re-send time. Never re-sent
        for an order the broker does not list. A cancel only: nothing is placed."""
        cur = store.get_order(ref)
        if not cur or cur.get("status") != order_state.CANCEL_REQUESTED or not ref.startswith("desk:"):
            return
        if cur.get("cancel_reason") != CANCEL_REASON_EXPIRED:
            return  # only a cancel the desk itself sent is re-sent (a broker PendingCancel is not the desk's request)
        b_status = str(getattr(getattr(trade, "orderStatus", None), "status", "") or "").strip()
        if b_status not in order_state.IB_CANCEL_RESEND_WORKING:
            return
        prev = cur.get("cancel_requested_utc")
        try:
            requested = settings.parse_utc(prev)
        except (TypeError, ValueError):
            return
        wait_s = self._cancel_resend_seconds()
        if self.clock() - requested < dt.timedelta(seconds=wait_s):
            return
        res = order_state.apply_broker_event(
            cur["status"], int(cur.get("filled_qty") or 0), int(cur.get("quantity") or 0), order_state.BrokerEvent(order_state.EV_CANCEL_RESEND)
        )
        if not (res.legal and res.send_cancel) or not self._lease_ok_for_cancel(ref):
            return
        req_s = self._now_iso()
        note = f"cancel re-sent: broker still lists the order as {b_status} {wait_s}s+ after the request ({prev})"
        if not store.note_cancel_resent(ref, previous_utc=prev, now_utc=req_s, message=note):
            return  # the re-send was not recorded: nothing is sent
        self._send_cancel(ib, trade)
        summary["cancel_resent"] += 1
        logger.warning("order %s: %s", ref, note)
        ib.sleep(min(0.5, self.wait_seconds))

    def _cancel_if_expired(self, store, ib, trade, ref: str, summary: dict) -> None:
        """Expired intraday LMT: CANCEL_REQUESTED (active, reservation kept) is written BEFORE cancelOrder is sent; the
        row ends CANCELLED only on a later broker report (a later reconcile run), never on ib_async's local status."""
        cur = store.get_order(ref)
        cancel_after = cur.get("cancel_after_utc") if cur else None
        if not cur or cur.get("order_type") != "LMT" or not cancel_after or not ref.startswith("desk:"):
            return
        if cur["status"] not in order_state.CANCELLABLE_STATUSES:
            return
        try:
            if self.clock() < settings.parse_utc(cancel_after):
                return
        except (TypeError, ValueError):
            return
        res = order_state.apply_broker_event(
            cur["status"], int(cur.get("filled_qty") or 0), int(cur.get("quantity") or 0), order_state.BrokerEvent(order_state.EV_CANCEL_REQUEST)
        )
        if not (res.legal and res.send_cancel) or not self._lease_ok_for_cancel(ref):
            return
        req_s = self._now_iso()
        ok = store.update_order_state(
            ref,
            status=order_state.CANCEL_REQUESTED,
            cancel_requested_utc=req_s,
            cancel_reason=CANCEL_REASON_EXPIRED,
            messages=[
                *(cur.get("messages") or []),
                "intraday LMT past its cancel-after: cancel requested (reservation kept until the broker confirms)",
            ],
        )
        row = store.get_order(ref)
        if not ok or row is None or row.get("status") != order_state.CANCEL_REQUESTED:
            return  # the request was not recorded: nothing is sent
        self._send_cancel(ib, trade)
        summary["cancel_requested"] += 1
        ib.sleep(min(0.5, self.wait_seconds))

    def _finish_reconcile_run(
        self, store, run_id, started, flags, mismatches, details, summary, coverage_update, max_incomplete, extra_incomplete=False
    ) -> None:
        completed = self.clock()
        full = all(flags.values()) and not extra_incomplete
        result = "MISMATCH" if mismatches else ("OK" if full else "INCOMPLETE")
        watermark = None
        if coverage_update is not None and flags["executions_ok"]:
            cov = store.advance_execution_coverage(
                run_id=run_id, reach_start_utc=coverage_update["reach_start"], read_utc=coverage_update["read_utc"], now_utc=completed
            )
            watermark = cov["watermark_utc"]
        store.record_reconcile_run(
            {
                "run_id": run_id,
                "started_utc": started,
                "completed_utc": completed,
                "lease_generation": self._lease_generation(),
                **flags,
                "execution_watermark_utc": watermark,
                "result": result,
                "details": _jsonable({**details, "mismatches": mismatches[:50], "summary": dict(summary)}),
            }
        )
        if mismatches:
            store.set_reconciliation_lock(
                reasons=sorted({m["kind"] for m in mismatches}), run_id=run_id, now_utc=completed, details=_jsonable(mismatches[:20])
            )
        elif not full:
            streak = store.incomplete_reconcile_streak()
            if streak > max_incomplete:
                store.set_reconciliation_lock(
                    reasons=["INCOMPLETE_COVERAGE"], run_id=run_id, now_utc=completed, details={"consecutive_incomplete_runs": streak}
                )
        elif store.get_reconciliation_lock() is not None:
            store.clear_reconciliation_lock(run_id=run_id, now_utc=completed)
        summary.update(
            result=result,
            coverage=dict(flags),
            mismatches=len(mismatches),
            reconciliation_required=store.reconciliation_required(),
        )
