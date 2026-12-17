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
from collections.abc import Callable, Mapping
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from event_desk import authz, lease, release_guard, settings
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


def _normalize_broker_status(status: str) -> str:
    s = (status or "").strip()
    mapping = {
        "PendingSubmit": "PRE_SUBMITTED",
        "ApiPending": "PRE_SUBMITTED",
        "PreSubmitted": "PRE_SUBMITTED",
        "Submitted": "SUBMITTED",
        "PartiallyFilled": "PARTIALLY_FILLED",
        "Filled": "FILLED",
        "PendingCancel": "SUBMITTED",
        "ApiCancelled": "CANCELLED",
        "Cancelled": "CANCELLED",
        "Inactive": "REJECTED",
        "Rejected": "REJECTED",
    }
    return mapping.get(s, s.upper() or "SUBMITTED")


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
            authz.verify_for_submit(
                intent,
                now_utc=now,
                kill_switch_active=kill_active,
                drawdown_halted=dd_halted,
                current_config_hash=cfg_hash,
                order_row=order_row,
                require_row_binding=True,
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
                    norm = _normalize_broker_status(t.orderStatus.status)
                    store.update_order_state(
                        ref,
                        status=norm,
                        broker_order_id=getattr(t.order, "orderId", None),
                        messages=["reconciled existing open order before submit"],
                    )
                    return store.get_order(ref) or intent.to_record()

            for f in ib.fills():
                if (getattr(f.execution, "orderRef", "") or "") == ref:
                    broker_has_ref = True
                    store.record_fill(
                        fill_id=str(f.execution.execId),
                        order_ref=ref,
                        filled_qty=int(dec(f.execution.shares)),
                        fill_price=dec(f.execution.price),
                        fill_utc=getattr(f, "time", None) or self.clock(),
                        exchange=str(getattr(f.execution, "exchange", "") or ""),
                    )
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
            norm_status = _normalize_broker_status(raw_status)
            ack_ts = self._now_iso()
            all_msgs = [*log_msgs, *(e["msg"] for e in errors)][:5]
            store.update_order_state(
                ref,
                status=norm_status,
                broker_order_id=getattr(trade.order, "orderId", None),
                sent_utc=sent_ts,
                broker_ack_utc=ack_ts,
                messages=all_msgs,
            )

            # Sync any immediate fills
            for fl in getattr(trade, "fills", []) or []:
                ex = fl.execution
                store.record_fill(
                    fill_id=str(ex.execId),
                    order_ref=ref,
                    filled_qty=int(dec(ex.shares)),
                    fill_price=dec(ex.price),
                    fill_utc=getattr(fl, "time", None) or ack_ts,
                    exchange=str(getattr(ex, "exchange", "") or ""),
                )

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
        """With a lease checker configured (the worker), a cancel is a broker write and needs the live lease. Without
        one (the reconcile CLI, which refuses while another process holds a live lease) nothing changes."""
        if self.lease_checker is None:
            return True
        try:
            self.lease_checker(self.clock())
        except Exception as exc:  # LeaseLost or the lease row cannot be read: no broker write
            logger.warning("worker lease check failed (%s: %s): cancel of %s skipped, order left as is", type(exc).__name__, exc, ref)
            return False
        return True

    def reconcile_orders(self, store) -> dict:
        with self._lock:
            return self._reconcile_orders_unlocked(store)

    def _reconcile_orders_unlocked(self, store) -> dict:
        """Reconcile active/PENDING_RECONCILE orders against IBKR openTrades & fills, and cancel expired intraday LMT orders."""
        open_orders = store.list_open_or_reconcile_orders()
        now = self.clock()
        now_s = self._now_iso()
        if not open_orders:
            return {"checked": 0, "updated": 0, "fills_recorded": 0, "cancelled": 0, "status": "NO_OPEN_ORDERS"}
        try:
            ib, _ = connect(self.port, CLIENT_ID_TRADE, False, self.ib_factory, expected_account=self.expected_account or None)
        except BrokerError as exc:
            return {"checked": len(open_orders), "updated": 0, "fills_recorded": 0, "cancelled": 0, "error": str(exc)}

        fills_recorded = 0
        updated = 0
        cancelled = 0
        try:
            if hasattr(ib, "reqAllOpenOrders"):
                ib.reqAllOpenOrders()
                ib.sleep(0.2)
            by_ref_trade = {}
            for t in ib.openTrades():
                r = getattr(t.order, "orderRef", "") or ""
                if r:
                    by_ref_trade[r] = t
            fills_by_ref: dict[str, list] = {}
            for fl in ib.fills():
                r = getattr(fl.execution, "orderRef", "") or ""
                if r:
                    fills_by_ref.setdefault(r, []).append(fl)

            for o in open_orders:
                ref = o["order_ref"]
                for fl in fills_by_ref.get(ref, []):
                    ex = fl.execution
                    comm = None
                    cr = getattr(fl, "commissionReport", None)
                    if cr is not None and getattr(cr, "commission", None) is not None:
                        comm = str(dec(cr.commission))
                    if store.record_fill(
                        fill_id=str(ex.execId),
                        order_ref=ref,
                        filled_qty=int(dec(ex.shares)),
                        fill_price=dec(ex.price),
                        fill_utc=getattr(fl, "time", None) or now_s,
                        commission=comm,
                        exchange=str(getattr(ex, "exchange", "") or ""),
                    ):
                        fills_recorded += 1

                cur = store.get_order(ref)
                if cur and cur["status"] == "FILLED":
                    updated += 1
                    continue

                trade = by_ref_trade.get(ref)
                if trade is not None:
                    norm = _normalize_broker_status(trade.orderStatus.status)
                    if cur and cur["filled_qty"] > 0 and cur["remaining_qty"] > 0 and norm in ("PRE_SUBMITTED", "SUBMITTED"):
                        norm = "PARTIALLY_FILLED"
                    store.update_order_state(
                        ref,
                        status=norm,
                        broker_order_id=getattr(trade.order, "orderId", None),
                        broker_ack_utc=cur.get("broker_ack_utc") or now_s if cur else now_s,
                    )
                    updated += 1
                    # Auto-cancel expired intraday LMT/DAY orders
                    cancel_after = o.get("cancel_after_utc")
                    if (
                        o["order_type"] == "LMT"
                        and cancel_after
                        and now >= settings.parse_utc(cancel_after)
                        and norm in ("PRE_SUBMITTED", "SUBMITTED", "PARTIALLY_FILLED")
                        and ref.startswith("desk:")
                        and self._lease_ok_for_cancel(ref)
                    ):
                        ib.cancelOrder(trade.order)
                        ib.sleep(min(0.5, self.wait_seconds))
                        after_status = _normalize_broker_status(trade.orderStatus.status)
                        if after_status == "CANCELLED":
                            store.update_order_state(
                                ref,
                                status="CANCELLED",
                                completed_utc=now_s,
                                messages=[*(o.get("messages") or []), "intraday order expired and cancelled"],
                            )
                            cancelled += 1
                else:
                    # Neither in openTrades nor completely filled -> check if PENDING_RECONCILE
                    if o["status"] == "PENDING_RECONCILE":
                        cur2 = store.get_order(ref)
                        if cur2 and cur2["filled_qty"] == 0:
                            store.update_order_state(
                                ref,
                                status="RECONCILE_NOT_FOUND",
                                completed_utc=now_s,
                                messages=[*(o.get("messages") or []), "reconciled with IBKR: order not found in openTrades or fills; not resent"],
                            )
                            updated += 1
        finally:
            ib.disconnect()
        return {"checked": len(open_orders), "updated": updated, "fills_recorded": fills_recorded, "cancelled": cancelled}
