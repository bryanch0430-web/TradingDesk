"""Position epochs and FIFO lots (schema v3, Phase 3 section C).

Pure functions over plain lists of dicts: no database, no broker, no release_guard. The caller passes in the counted
fills that ledger.latest_revisions returned (this module never de-duplicates executions itself), the order rows keyed
by order_ref and the research decisions keyed by research_id.

Fill order everywhere: (fill_utc, rowid, fill_id). A fill whose fill_utc cannot be parsed is not used and is reported
in `anomalies` (BAD_FILL_TIME).

- build_lots: FIFO lots per symbol, one lot per desk BUY order (its counted fills summed). SELL fills consume the
  oldest lot with remaining quantity first. A SELL larger than the open lots is reported (OVERSELL), never raised.
- newest_open_lot: the newest lot with remaining quantity > 0 (no production caller; kept for tests and display).
  Lots are a derived view for epochs, the exit incident engine and display; exit parameters come from the Phase 2
  rule only (exits.entry_params).
- derive_epochs: flat -> non-zero opens an epoch, back to flat closes it; several buys inside one epoch stay one.
  The desk is long-only: a SELL beyond the net quantity clamps the position at zero and is reported (OVERSELL).
- reconcile_epochs_with_snapshot: epoch rows to open / close from a CONNECTED, fresh holdings snapshot. When
  snapshot_ok is false nothing is ever returned.
- epoch_token / compare_tokens: the token carried by authz intents and the submit-time check (BUY refuses on a
  changed token; SELL never refuses; a legacy or missing token is "unknown" and refuses nothing by itself).
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterable, Mapping
from decimal import Decimal

from event_desk import commission as cm
from event_desk import settings

LIVE_SOURCE_MODE = "live"
SOURCE_DESK_FILLS = "desk_fills"
SOURCE_BROKER_SNAPSHOT = "broker_snapshot"

BAD_FILL_TIME = "BAD_FILL_TIME"
BAD_FILL = "BAD_FILL"
OVERSELL = "OVERSELL"
NOT_LIVE_ORDER = "NOT_LIVE_ORDER"
ORDER_FILL_MISMATCH = "ORDER_FILL_MISMATCH"
BAD_SNAPSHOT_QTY = "BAD_SNAPSHOT_QTY"

_ZERO = Decimal(0)
_TOKEN_RE = re.compile(r"^(ep|flat):([^:\s]+):(\d+)$")


# ---------------------------------------------------------------- helpers


def _sym(value) -> str:
    return str(value or "").strip().upper()


def _anomaly(kind: str, row: dict | None = None, **extra) -> dict:
    out = {"kind": kind}
    if row is not None:
        for k in ("fill_id", "order_ref", "symbol", "action", "fill_utc"):
            if row.get(k) is not None:
                out[k] = row.get(k)
    out.update(extra)
    return out


def _iso(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).isoformat()


def _rowid(row: dict) -> int | None:
    for k in ("rowid", "id"):
        try:
            return int(row[k])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def _ordered_fills(fills: Iterable[dict]) -> tuple[list[tuple[dt.datetime, dict]], list[dict]]:
    """(fills with a parseable fill_utc in (fill_utc, rowid, fill_id) order, anomalies)."""
    good: list[tuple[tuple, dt.datetime, dict]] = []
    anomalies: list[dict] = []
    for pos, f in enumerate(fills):
        try:
            ts = settings.parse_utc(f["fill_utc"])
        except (KeyError, TypeError, ValueError):
            anomalies.append(_anomaly(BAD_FILL_TIME, f))
            continue
        rid = _rowid(f)
        # a fill without rowid sorts after the ones that have one at the same instant, then by fill_id, then input order
        key = (ts, 0 if rid is not None else 1, rid if rid is not None else 0, str(f.get("fill_id") or ""), pos)
        good.append((key, ts, f))
    good.sort(key=lambda t: t[0])
    return [(ts, f) for _, ts, f in good], anomalies


def _qty(row: dict) -> Decimal | None:
    q = cm.to_decimal(row.get("filled_qty"))
    return q if q is not None and q > 0 else None


def _legacy_float(value) -> float | None:
    """exits.py's legacy conversion float(value or 0), without raising: invalid -> 0.0."""
    d = cm.to_decimal(value) if value not in (None, "") else _ZERO
    return float(d) if d is not None else 0.0


def _legacy_int(value) -> int | None:
    d = cm.to_decimal(value) if value not in (None, "") else _ZERO
    return int(d) if d is not None else 0


def _buy_decision(decisions: Iterable[dict] | None, symbol: str) -> dict | None:
    for dec in decisions or []:
        if _sym(dec.get("symbol")) == symbol and dec.get("action") == "BUY":
            return dec
    return None


def _positive_finite(value) -> bool:
    d = cm.to_decimal(value)
    return d is not None and d > 0


# ---------------------------------------------------------------- lots


def build_lots(
    counted_fills: list[dict],
    orders_by_ref: Mapping[str, dict],
    decisions_by_research: Mapping[str, list[dict]],
) -> dict:
    """FIFO lots per symbol from counted fills (ledger.latest_revisions output).

    Returns {"lots": {SYM: [lot, ...] oldest first}, "anomalies": [...]}. A lot is one desk BUY order:
    order_ref, research_id, symbol, entry_utc (its first counted fill), quantity, remaining_qty, entry_price
    (fill-weighted average, Decimal), stop_pct, holding_days, playbook (from the entry decision, converted exactly as
    exits.py did: missing decision -> None, missing value -> 0), params_valid (False when stop_pct or holding_days is
    not a positive finite number: a legacy entry; informational, nothing reads it for exits).

    A fill is not used when its order row is missing (its SELL still consumes lots: the shares left), when the order
    row's source_mode is set and is not "live" (NOT_LIVE_ORDER), or when the order row's symbol / action differs
    (ORDER_FILL_MISMATCH). A BUY fill with no order row makes no lot (no entry parameters) but is reported.
    """
    ordered, anomalies = _ordered_fills(counted_fills)
    lots: dict[str, list[dict]] = {}
    by_ref: dict[str, dict] = {}
    seq = 0
    for ts, f in ordered:
        sym = _sym(f.get("symbol"))
        action = str(f.get("action") or "")
        qty = _qty(f)
        if not sym or qty is None or action not in ("BUY", "SELL"):
            anomalies.append(_anomaly(BAD_FILL, f))
            continue
        ref = str(f.get("order_ref") or "")
        order = orders_by_ref.get(ref)
        if order is not None:
            mode = order.get("source_mode")
            if mode is not None and mode != LIVE_SOURCE_MODE:
                anomalies.append(_anomaly(NOT_LIVE_ORDER, f, source_mode=mode))
                continue
            if _sym(order.get("symbol")) != sym or str(order.get("action") or "") != action:
                anomalies.append(_anomaly(ORDER_FILL_MISMATCH, f))
                continue
        if action == "BUY":
            if order is None:
                anomalies.append(_anomaly("ORDER_NOT_FOUND", f))
                continue
            lot = by_ref.get(ref)
            price = cm.to_decimal(f.get("fill_price"))
            if price is None or price <= 0:
                anomalies.append(_anomaly(BAD_FILL, f))
                continue
            if lot is None:
                research_id = order.get("research_id") or f.get("research_id")
                dec = _buy_decision(decisions_by_research.get(str(research_id or "")), sym)
                stop_pct = _legacy_float(dec.get("stop_pct")) if dec is not None else None
                holding_days = _legacy_int(dec.get("holding_days")) if dec is not None else None
                lot = {
                    "symbol": sym,
                    "order_ref": ref,
                    "research_id": research_id,
                    "entry_utc": _iso(ts),
                    "quantity": _ZERO,
                    "remaining_qty": _ZERO,
                    "entry_price": None,
                    "_cost": _ZERO,
                    "stop_pct": stop_pct,
                    "holding_days": holding_days,
                    "playbook": dec.get("playbook") if dec is not None else None,
                    # the order row's own values, as exits._latest_entry_for_symbol returned them (raw strings)
                    "order_first_fill_utc": order.get("first_fill_utc"),
                    "order_avg_fill_price": order.get("avg_fill_price"),
                    "decision_ref_price": order.get("decision_ref_price"),
                    "params_valid": dec is not None and _positive_finite(dec.get("stop_pct")) and _positive_finite(dec.get("holding_days")),
                    "seq": seq,
                }
                seq += 1
                by_ref[ref] = lot
                lots.setdefault(sym, []).append(lot)
            lot["quantity"] += qty
            lot["remaining_qty"] += qty
            lot["_cost"] += qty * price
            lot["entry_price"] = lot["_cost"] / lot["quantity"]
            continue
        # SELL: consume the oldest open lots first
        left = qty
        for lot in lots.get(sym, []):
            if left <= 0:
                break
            take = min(lot["remaining_qty"], left)
            lot["remaining_qty"] -= take
            left -= take
        if left > 0:
            anomalies.append(_anomaly(OVERSELL, f, unmatched_qty=left))
    for sym_lots in lots.values():
        for lot in sym_lots:
            lot.pop("_cost", None)
    return {"lots": lots, "anomalies": anomalies}


def _lots_of(lots, symbol: str) -> list[dict]:
    if isinstance(lots, Mapping) and "lots" in lots and isinstance(lots["lots"], Mapping):
        lots = lots["lots"]
    if isinstance(lots, Mapping):
        return list(lots.get(symbol) or [])
    return [lot for lot in lots or [] if _sym(lot.get("symbol")) == symbol]


def newest_open_lot(lots, symbol: str) -> dict | None:
    """The newest lot of `symbol` with remaining quantity > 0, else None. `lots` is build_lots output (or its "lots")."""
    sym = _sym(symbol)
    open_lots = [lot for lot in _lots_of(lots, sym) if (cm.to_decimal(lot.get("remaining_qty")) or _ZERO) > 0]
    if not open_lots:
        return None
    return max(open_lots, key=lambda lot: (settings.parse_utc(lot["entry_utc"]), lot.get("seq", 0)))


# ---------------------------------------------------------------- epochs


def epoch_id(symbol: str, n: int) -> str:
    return f"ep:{_sym(symbol)}:{int(n)}"


def derive_epochs(counted_fills: list[dict]) -> dict:
    """{"epochs": {SYM: [epoch, ...] by n}, "anomalies": [...]} from counted fills, source "desk_fills".

    An epoch: symbol, n (1, 2, ...), epoch_id "ep:{SYM}:{n}", opened_utc, closed_utc (None while open), source.
    """
    ordered, anomalies = _ordered_fills(counted_fills)
    epochs: dict[str, list[dict]] = {}
    net: dict[str, Decimal] = {}
    for ts, f in ordered:
        sym = _sym(f.get("symbol"))
        action = str(f.get("action") or "")
        qty = _qty(f)
        if not sym or qty is None or action not in ("BUY", "SELL"):
            anomalies.append(_anomaly(BAD_FILL, f))
            continue
        cur = net.get(sym, _ZERO)
        rows = epochs.setdefault(sym, [])
        if action == "BUY":
            if cur == 0:
                n = len(rows) + 1
                rows.append(
                    {"symbol": sym, "n": n, "epoch_id": epoch_id(sym, n), "opened_utc": _iso(ts), "closed_utc": None, "source": SOURCE_DESK_FILLS}
                )
            net[sym] = cur + qty
            continue
        if qty > cur:
            anomalies.append(_anomaly(OVERSELL, f, unmatched_qty=qty - cur))
        if cur > 0 and qty >= cur:
            rows[-1]["closed_utc"] = _iso(ts)
        net[sym] = max(cur - qty, _ZERO)
    return {"epochs": {s: r for s, r in epochs.items() if r}, "anomalies": anomalies}


def _epoch_rows(epochs) -> list[dict]:
    if isinstance(epochs, Mapping) and "epochs" in epochs and isinstance(epochs["epochs"], Mapping):
        epochs = epochs["epochs"]
    if isinstance(epochs, Mapping):
        return [row for rows in epochs.values() for row in rows or []]
    return list(epochs or [])


def _n(row: dict) -> int:
    try:
        return int(row.get("n") or 0)
    except (TypeError, ValueError):
        return 0


def _symbol_epochs(epochs, symbol: str) -> list[dict]:
    return sorted((r for r in _epoch_rows(epochs) if _sym(r.get("symbol")) == symbol), key=_n)


def _open_epoch(rows: list[dict]) -> dict | None:
    open_rows = [r for r in rows if not r.get("closed_utc")]
    return max(open_rows, key=_n) if open_rows else None


def reconcile_epochs_with_snapshot(epochs, broker_qty_by_symbol: Mapping[str, object] | None, snapshot_ok: bool, now_utc: dt.datetime) -> dict:
    """{"open": [new epoch rows], "close": [{"symbol", "epoch_id", "n", "closed_utc"}], "anomalies": [...]}.

    snapshot_ok must be true only for a CONNECTED snapshot no older than snapshot_max_age_seconds; when it is false
    nothing is returned. A symbol held at the broker (quantity != 0) with no open epoch opens epoch n = last n + 1 with
    source "broker_snapshot"; an open epoch whose symbol the broker does not hold (quantity 0 or absent) is closed. A
    quantity that is not a finite number changes nothing for that symbol.
    """
    out: dict = {"open": [], "close": [], "anomalies": []}
    if snapshot_ok is not True or broker_qty_by_symbol is None:
        return out
    if now_utc.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    now_iso = _iso(now_utc)
    qty: dict[str, Decimal] = {}
    bad: set[str] = set()
    for raw_sym, raw_qty in broker_qty_by_symbol.items():
        sym = _sym(raw_sym)
        if not sym:
            continue
        d = cm.to_decimal(raw_qty)
        if d is None:
            bad.add(sym)
            out["anomalies"].append({"kind": BAD_SNAPSHOT_QTY, "symbol": sym, "quantity": raw_qty})
            continue
        qty[sym] = qty.get(sym, _ZERO) + d
    symbols = {_sym(r.get("symbol")) for r in _epoch_rows(epochs)} | set(qty)
    for sym in sorted(s for s in symbols if s and s not in bad):
        rows = _symbol_epochs(epochs, sym)
        cur = _open_epoch(rows)
        held = qty.get(sym, _ZERO) != 0
        if held and cur is None:
            n = max((_n(r) for r in rows), default=0) + 1
            out["open"].append(
                {"symbol": sym, "n": n, "epoch_id": epoch_id(sym, n), "opened_utc": now_iso, "closed_utc": None, "source": SOURCE_BROKER_SNAPSHOT}
            )
        elif not held and cur is not None:
            out["close"].append({"symbol": sym, "epoch_id": cur.get("epoch_id") or epoch_id(sym, _n(cur)), "n": _n(cur), "closed_utc": now_iso})
    return out


def epoch_token(symbol: str, epochs) -> str:
    """The open epoch_id of `symbol`, else "flat:{SYM}:{last n}" ("flat:{SYM}:0" when it never had one)."""
    sym = _sym(symbol)
    rows = _symbol_epochs(epochs, sym)
    cur = _open_epoch(rows)
    if cur is not None:
        return cur.get("epoch_id") or epoch_id(sym, _n(cur))
    return f"flat:{sym}:{max((_n(r) for r in rows), default=0)}"


def is_known_token(token) -> bool:
    """True for "ep:{SYM}:{n}" / "flat:{SYM}:{n}". A legacy label (an order_ref, "epoch:...") or None is unknown."""
    return isinstance(token, str) and _TOKEN_RE.match(token) is not None


def compare_tokens(intent_token, current_token, action: str) -> tuple[bool, str]:
    """(refuse, note) for the submit gate.

    SELL: never refuses; a difference is only noted. BUY: an unknown intent token (legacy label or missing) refuses
    nothing by itself; a known intent token refuses when it differs from the current token, or when the current token
    is unknown (it cannot be verified). Any other action refuses.
    """
    act = str(action or "").strip().upper()
    if act == "SELL":
        if not is_known_token(intent_token):
            return False, f"SELL: intent token {intent_token!r} is unknown (legacy or missing); not refused"
        if intent_token != current_token:
            return False, f"SELL: position epoch changed {intent_token} -> {current_token}; logged only, not refused"
        return False, "SELL: epoch token matches"
    if act == "BUY":
        if not is_known_token(intent_token):
            return False, f"BUY: intent token {intent_token!r} is unknown (legacy or missing); not refused by the epoch check"
        if not is_known_token(current_token):
            return True, f"BUY: current epoch token {current_token!r} cannot be verified; refused"
        if intent_token != current_token:
            return True, f"BUY: position epoch changed {intent_token} -> {current_token} since the decision; refused"
        return False, "BUY: epoch token matches"
    return True, f"unknown action {action!r}; refused"
