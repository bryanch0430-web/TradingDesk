"""Phase 4 wave 2: the BUY caps wiring (items 1, 2, 3 and the pending-corporate-action cap). BUY ONLY.

Two functions, one on each side of the reservation transaction:

- `build_hook(...)` runs in `risk.evaluate_and_reserve` BEFORE the transaction, only for a BUY. It parses the
  `[portfolio_limits]`, `[risk_sizing]`, `[cash_check]` and `[[corporate_actions]]` config, reads the holdings snapshot
  (account values, positions), the daily bars (cache read, `MarketDataService.get_daily_bars`) for the correlation table
  and the held closes, and returns a frozen `BuyCapsHook` whose `caps_fn` is arithmetic only. Any problem is returned as a
  list of named refusals (never raised); `risk.py` also wraps the call in `except Exception`.
- `evaluate_in_tx(conn, hook, ...)` runs in `store.reserve_and_create_order`, INSIDE `BEGIN IMMEDIATE`, in the BUY branch
  only. It reads SQLite only (fill / status times for the snapshot-freshness rule) and does arithmetic: the reservation map
  for ALL symbols, the four existing caps as share counts, `buy_caps.evaluate`, and one INSERT of the v5 record row. It
  never raises: any error is the refusal `BUY_CAPS_ERROR: <type>`.

Nothing here is reachable from a SELL: a SELL never builds a hook and the store calls `evaluate_in_tx` only for a BUY.

Rules fixed here (each named in ARCHITECTURE.md section 13):
- No default for any limit; a missing / invalid section refuses every BUY with the module's `*_CONFIG_INVALID` code.
- Snapshot freshness (BUY only, shared by the cash and the portfolio inputs): the BUY is refused with `BUY_SNAPSHOT_STALE`
  when any fill (`order_fills.fill_utc`, `orders.first_fill_utc`) or the end of an order that has filled shares
  (`orders.completed_utc` / `terminal_confirmed_utc` with `filled_qty > 0`) is at or after the snapshot's `taken_utc`
  (whole seconds, so the same second counts as after), or when `taken_utc` is missing or unreadable. An order that ended
  with no fill (BLOCKED, CANCELLED unfilled) moved no shares or cash, so it does not count.
- Cash tags are used only when the snapshot says they are USD: `currency_info.base_currency == "USD"`, or the tag was
  converted with a recorded rate (`native_values` + `fx_base_per_usd` > 0). Else `CASH_CURRENCY_UNVERIFIED`. Known limit:
  `ibkr._extract_account_values` reports USD also when it took a `BASE` row unconverted (not verifiable here).
- Reserved BUY notional per symbol: an active desk BUY counts `reserved_notional * remaining_qty / quantity`, an unmanaged
  broker BUY counts `quantity * limit price`, or its OWN symbol's last daily close, or (none) the largest price in the book.
  Each amount is rounded UP to the cent, and `reserved_buy_total` is the exact sum of that map.
- The candidate needs at least `corr_min_returns` daily returns, else `PORTFOLIO_INPUT_INVALID` (no correlation input).
  A held symbol without bars counts as grouped with everything and is priced by `portfolio_limits`' avg-cost rule.
- A held close is used when its bar is at most HELD_CLOSE_MAX_AGE_DAYS calendar days old; older closes only raise the
  avg-cost fallback price (`HeldLine.stale_close`).
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from fractions import Fraction
from types import MappingProxyType

from event_desk import buy_caps, cash_check, corporate_actions, portfolio_limits, release_guard, risk_sizing, settings

SNAPSHOT_STALE = "BUY_SNAPSHOT_STALE"
HOOK_MISSING = "BUY_CAPS_HOOK_MISSING"
CURRENCY_UNVERIFIED = "CASH_CURRENCY_UNVERIFIED"
CA_CONFIG_INVALID = "CORPORATE_ACTION_CONFIG_INVALID"
HELD_CLOSE_MAX_AGE_DAYS = 10

BC = buy_caps.BindingConstraint

BUY_CAP_RECORDS_DDL = """
CREATE TABLE IF NOT EXISTS buy_cap_records (
    risk_id TEXT PRIMARY KEY,
    order_ref TEXT NOT NULL,
    symbol TEXT NOT NULL,
    binding_constraint TEXT,
    initial_risk_usd TEXT,
    position_risk_usd TEXT,
    final_qty INTEGER NOT NULL,
    record_json TEXT NOT NULL,
    created_utc TEXT NOT NULL
)
"""
BUY_CAP_RECORDS_INDEX = "CREATE INDEX IF NOT EXISTS idx_buy_cap_records_order ON buy_cap_records(order_ref)"


@dataclass(frozen=True)
class BuyCapsHook:
    """Frozen pre-transaction inputs. `caps_fn` is arithmetic only (no file, network, clock or logging)."""

    caps_fn: Callable[[buy_caps.TxView], Sequence[buy_caps.CapCandidate]]
    prices: Mapping[str, Decimal]  # last daily close per symbol (pricing of no-limit broker BUYs)
    max_price: Decimal | None  # the largest known price in the book (fallback for a symbol without a close)
    snapshot_taken_utc: dt.datetime


@dataclass(frozen=True)
class CapsOutcome:
    qty: int
    refusals: tuple[str, ...]
    binding: str


# ---------------------------------------------------------------------------------------------- pre-transaction


def _dec(x: object) -> Decimal | None:
    try:
        if x is None or isinstance(x, bool):
            return None
        d = Decimal(str(x).strip())
    except (ArithmeticError, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _currency_verified(ci: object, tag: str) -> bool:
    if not isinstance(ci, Mapping):
        return False
    if ci.get("base_currency") == "USD":
        return True
    native = ci.get("native_values")
    fx = _dec(ci.get("fx_base_per_usd"))
    return isinstance(native, Mapping) and tag in native and fx is not None and fx > 0


def _cash_values(snap: Mapping, tags: Sequence[str]) -> tuple[dict[str, Decimal], list[str]]:
    vals = snap.get("values") or {}
    out: dict[str, Decimal] = {}
    refusals: list[str] = []
    for tag in tags:
        if not isinstance(vals, Mapping) or tag not in vals:
            continue  # cash_check refuses an absent tag (CASH_INPUT_MISSING)
        if not _currency_verified(snap.get("currency_info"), tag):
            refusals.append(f"{CURRENCY_UNVERIFIED}: {tag} is not known to be USD (snapshot currency_info)")
            continue
        d = _dec(vals[tag])
        if d is not None:
            out[tag] = d
    return out, refusals


def _returns(bars: Sequence) -> dict[dt.date, Decimal] | None:
    out: dict[dt.date, Decimal] = {}
    prev = None
    for b in bars:
        c = _dec(getattr(b, "c", None))
        d = getattr(b, "d", None)
        if c is None or c <= 0 or not isinstance(d, dt.date):
            return None
        if prev is not None:
            out[d] = c / prev - 1
        prev = c
    return out


def build_hook(
    *,
    cfg: Mapping,
    holdings_snapshot: Mapping,
    market_data,
    decision: Mapping,
    symbol: str,
    now_utc: dt.datetime,
) -> BuyCapsHook | list[str]:
    """Pre-transaction inputs for one BUY. Returns the hook, or a non-empty list of named refusals. Raises nothing it can
    avoid; the caller still wraps it in `except Exception` (critique X1)."""
    refusals: list[str] = []
    pcfg = portfolio_limits.load_config(cfg)
    rcfg = risk_sizing.load_config(cfg)
    ccfg = cash_check.load_config(cfg)
    for c in (pcfg, rcfg, ccfg):
        if isinstance(c, buy_caps.ConfigInvalid):
            refusals.append(c.reason)
    try:
        actions = corporate_actions.load_actions(cfg)
    except corporate_actions.CorporateActionConfigError as exc:
        refusals.append(f"{CA_CONFIG_INVALID}: {'; '.join(exc.errors)[:300]}")
        actions = []
    if refusals:
        return refusals
    assert isinstance(pcfg, portfolio_limits.PortfolioConfig) and isinstance(ccfg, cash_check.CashConfig)

    snap = holdings_snapshot if isinstance(holdings_snapshot, Mapping) else {}
    try:
        taken = settings.parse_utc(snap["taken_utc"])
    except (KeyError, TypeError, ValueError):
        return [f"{SNAPSHOT_STALE}: holdings snapshot has no readable taken_utc"]

    cash_values, cash_refusals = _cash_values(snap, ccfg.binding_tags)
    if cash_refusals:
        return cash_refusals

    stop = _dec(decision.get("stop_pct")) if isinstance(decision, Mapping) else None
    if stop is None or stop <= 0:
        return [f"{risk_sizing.INPUT_INVALID}: BUY stop_pct is not a positive number"]

    ny_today = now_utc.astimezone(settings.NY).date()
    pending = corporate_actions.pending_actions(actions, [symbol], ny_today, ())

    # held book (every line counts; a non-STK line is its own key so it never mixes with the STK quantity)
    raw_lines: list[tuple[str, Decimal, Decimal | None]] = []
    for p in snap.get("positions") or []:
        if not isinstance(p, Mapping):
            return [f"{portfolio_limits.INPUT_INVALID}: a held position is malformed"]
        psym = str(p.get("symbol") or "")
        qty = _dec(p.get("quantity") or 0)
        if not psym or qty is None:
            return [f"{portfolio_limits.INPUT_INVALID}: held position {psym or '?'} has no readable quantity"]
        key = psym if p.get("sec_type", "STK") == "STK" else f"{psym}:{p.get('sec_type')}"
        raw_lines.append((key, qty, _dec(p.get("avg_cost"))))

    # daily bars: the candidate, the universe and every held STK symbol the release guard allows (cache reads)
    universe = [str(f) for f in pcfg.funds]
    wanted = [symbol, *universe, *(k for k, _q, _a in raw_lines if ":" not in k)]
    returns: dict[str, dict] = {}
    last_close: dict[str, tuple[dt.date, Decimal]] = {}
    for s in dict.fromkeys(wanted):
        if release_guard.is_excluded(s):
            continue
        try:
            bars = market_data.get_daily_bars(s, as_of_date=ny_today)
        except Exception:
            continue
        if not bars:
            continue
        r = _returns(bars)
        if r is not None:
            returns[s] = r
            last_close[s] = (bars[-1].d, _dec(bars[-1].c))  # type: ignore[assignment]
    need = pcfg.corr_min_returns
    if len(returns.get(symbol) or {}) < need:
        return [f"{portfolio_limits.INPUT_INVALID}: {symbol} has fewer than {need} daily returns; correlation groups cannot be built"]

    held: list[portfolio_limits.HeldLine] = []
    for key, qty, avg in raw_lines:
        close = stale = None
        lc = last_close.get(key)
        if lc is not None:
            if (ny_today - lc[0]).days <= HELD_CLOSE_MAX_AGE_DAYS:
                close = lc[1]
            else:
                stale = lc[1]
        held.append(portfolio_limits.HeldLine(symbol=key, qty=qty, close=close, avg_cost=avg, stale_close=stale))

    table = portfolio_limits.correlations(pcfg, returns)
    groups = portfolio_limits.build_groups(pcfg, table)
    prices = {s: c for s, (_d, c) in last_close.items() if c is not None and c > 0}
    known = [*prices.values(), *(a for _k, _q, a in raw_lines if a is not None and a > 0)]
    caps_fn = buy_caps.combine(
        portfolio_limits.make_portfolio_caps(pcfg, portfolio_limits.PortfolioInputs(held=tuple(held), groups=groups)),
        risk_sizing.make_risk_budget_cap(rcfg, stop),
        cash_check.make_cash_cap(ccfg, cash_values),
        buy_caps.make_corporate_action_cap([a.key for a in pending]),
    )
    return BuyCapsHook(
        caps_fn=caps_fn,
        prices=MappingProxyType(prices),
        max_price=max(known) if known else None,
        snapshot_taken_utc=taken,
    )


# ---------------------------------------------------------------------------------------------- inside the transaction


def _changed_since(conn, taken: dt.datetime) -> str | None:
    """A fill or order end at or after `taken` (whole seconds), or an unreadable time on/after that day; else None."""
    day = (taken - dt.timedelta(days=1)).date().isoformat()  # one day of slack for stored offsets other than UTC
    rows = conn.execute("SELECT fill_utc AS t FROM order_fills WHERE substr(fill_utc, 1, 10) >= ?", (day,)).fetchall()
    times = [r["t"] for r in rows]
    for col, cond in (("first_fill_utc", ""), ("completed_utc", " AND filled_qty > 0"), ("terminal_confirmed_utc", " AND filled_qty > 0")):
        sql = f"SELECT {col} AS t FROM orders WHERE {col} IS NOT NULL AND substr({col}, 1, 10) >= ?{cond}"
        times.extend(r["t"] for r in conn.execute(sql, (day,)).fetchall())
    for t in times:
        try:
            ts = settings.parse_utc(t)
        except (TypeError, ValueError):
            return f"a fill / order time {str(t)[:40]!r} cannot be read"
        if ts >= taken:
            return f"a fill or order status change at {ts.isoformat()} is not in the holdings snapshot taken {taken.isoformat()}"
    return None


def _cent_up(f: Fraction) -> Decimal:
    return Decimal(math.ceil(f * 100)).scaleb(-2)


def _reserved_by_symbol(active_rows, broker_open_orders, hook: BuyCapsHook, sizing_price: Decimal) -> dict[str, Decimal]:
    acc: dict[str, Fraction] = {}
    active_refs = set()
    for r in active_rows:
        active_refs.add(r["order_ref"])
        if r["action"] != "BUY":
            continue
        q, rem = int(r["quantity"]), int(r["remaining_qty"])
        amt = Fraction(Decimal(str(r["reserved_notional"] or "0"))) * rem / q if q > 0 else Fraction(0)
        acc[str(r["symbol"])] = acc.get(str(r["symbol"]), Fraction(0)) + amt
    fallback = max(hook.max_price or Decimal(0), sizing_price)
    for bo in broker_open_orders or []:
        ref = str(bo.get("order_ref") or "")
        if (ref and ref in active_refs) or bo.get("action") != "BUY":
            continue
        bsym = str(bo.get("symbol") or "?")
        bq = Decimal(str(bo.get("quantity") or "0"))
        lp = _dec(bo.get("limit_price"))
        px = lp if lp is not None and lp > 0 else (hook.prices.get(bsym) or fallback)
        acc[bsym] = acc.get(bsym, Fraction(0)) + Fraction(bq) * Fraction(px)
    return {s: _cent_up(v) for s, v in acc.items()}


def _shares(x: Decimal, px: Decimal) -> int:
    return max(0, int((x / px).to_integral_value(rounding=ROUND_DOWN)))


def _base_candidates(
    *, nlv: Decimal, sizing_price: Decimal, requested_size_pct: Decimal, proposed_qty: int | None, avail_budget: Decimal, sym_room: Decimal
) -> dict:
    """The store's four existing caps as whole shares, with the store's own Decimal rounding (their min is its qty)."""
    base = {
        BC.REQUESTED_SIZE_PCT: _shares(nlv * requested_size_pct / Decimal(100), sizing_price),
        BC.AVAILABLE_FUNDS: _shares(avail_budget, sizing_price),
        BC.SYMBOL_CAP: _shares(sym_room, sizing_price),
    }
    if proposed_qty is not None and proposed_qty > 0:
        base[BC.PROPOSED_QTY] = _shares(Decimal(proposed_qty) * sizing_price, sizing_price)
    return base


def _persist(conn, *, risk_id: str, order_ref: str, symbol: str, binding: str | None, qty: int, record: dict, now_utc: dt.datetime) -> None:
    init = buy_caps.parse_dec_str(record.get("risk.initial_risk_usd_order"))
    pos = buy_caps.parse_dec_str(record.get("risk.position_risk_usd"))
    conn.execute(
        "INSERT INTO buy_cap_records (risk_id, order_ref, symbol, binding_constraint, initial_risk_usd, position_risk_usd,"
        " final_qty, record_json, created_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            risk_id,
            order_ref,
            symbol,
            binding,
            str(init) if init is not None else None,
            str(pos) if pos is not None else None,
            int(qty),
            json.dumps(record, ensure_ascii=False),
            now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        ),
    )


def mark_refused(conn, *, risk_id: str, reason: str) -> None:
    """The order was refused AFTER the caps passed (authorization error, replay, another reason): the record keeps
    what the caps computed but its final_qty becomes 0, initial risk 0.00 and position risk not recorded. No row: no-op."""
    row = conn.execute("SELECT record_json FROM buy_cap_records WHERE risk_id = ? AND final_qty > 0", (risk_id,)).fetchone()
    if row is None:
        return
    rec = json.loads(row[0])
    rec["refused_after_caps"] = str(reason)[:500]
    conn.execute(
        "UPDATE buy_cap_records SET final_qty = 0, initial_risk_usd = '0.00', position_risk_usd = NULL, record_json = ? WHERE risk_id = ?",
        (json.dumps(rec, ensure_ascii=False), risk_id),
    )


def evaluate_in_tx(
    conn,
    hook: object,
    *,
    risk_id: str,
    order_ref: str,
    symbol: str,
    sizing_price: Decimal,
    nlv: Decimal,
    held_qty: Decimal,
    requested_size_pct: Decimal,
    proposed_qty: int | None,
    avail_budget: Decimal,
    sym_room: Decimal,
    active_rows,
    broker_open_orders,
    now_utc: dt.datetime,
) -> CapsOutcome:
    """BUY only, inside the reservation transaction. Never raises."""
    try:
        if not isinstance(hook, BuyCapsHook):
            return CapsOutcome(0, (f"{buy_caps.INPUT_INVALID}: no BUY caps inputs were built",), "NONE")
        stale = _changed_since(conn, hook.snapshot_taken_utc)
        if stale is not None:
            reason = f"{SNAPSHOT_STALE}: {stale}"
            rec = {"v": buy_caps.RECORD_VERSION, "qty": 0, "binding": "NONE", "refusal_count": 1, "refusal.0": reason}
            _persist(conn, risk_id=risk_id, order_ref=order_ref, symbol=symbol, binding=None, qty=0, record=rec, now_utc=now_utc)
            return CapsOutcome(0, (reason,), "NONE")
        by_sym = _reserved_by_symbol(active_rows, broker_open_orders, hook, sizing_price)
        view = {
            "symbol": symbol,
            "sizing_price": sizing_price,
            "nlv": nlv,
            "held_qty": held_qty,
            "reserved_buy_total": sum(by_sym.values(), Decimal(0)),
            "reserved_buy_by_symbol": by_sym,
            "base_candidates": _base_candidates(
                nlv=nlv,
                sizing_price=sizing_price,
                requested_size_pct=requested_size_pct,
                proposed_qty=proposed_qty,
                avail_budget=avail_budget,
                sym_room=sym_room,
            ),
        }
        r = buy_caps.evaluate(view, hook.caps_fn)
        binding = r.binding.value if r.binding is not None else None
        _persist(conn, risk_id=risk_id, order_ref=order_ref, symbol=symbol, binding=binding, qty=r.qty, record=r.record, now_utc=now_utc)
        return CapsOutcome(r.qty, tuple(r.refusals), r.binding_name)
    except Exception as exc:  # never propagates out of the reservation (critique X1) ...
        if not getattr(conn, "in_transaction", True):  # ... unless SQLite aborted the transaction: never go on outside it
            raise
        return CapsOutcome(0, (f"{buy_caps.ERROR}: {type(exc).__name__}",), "NONE")
