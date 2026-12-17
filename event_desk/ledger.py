"""The three Phase 2 ledgers, built from unfiltered store rows passed in by the caller.

Pure functions: no database, no broker, no release_guard (deterministic code must see every real obligation).

- BROKER_PAPER_LEDGER: every recorded broker execution of the paper account, latest revision of each execution only.
- OBSERVED_STRATEGY_LEDGER (the default): real fills of the desk's own orders whose source_mode is "live".
- COUNTERFACTUAL_LEDGER: OBSERVED plus the APPLIED simulated exits of downtime_exits (trades.apply_backfill). Every
  simulated row is labelled. Never the default; never for risk, sizing, drawdown or the LLM.

Pairing rule (identical to trades.py, whose `_walk` and `_Trade` are reused): one trade is a flat-to-flat round
trip per symbol in (fill_utc, fill_id) order, average-cost basis; a SELL beyond the open quantity, or with nothing
open, makes the trade INCOMPLETE (no P&L). gross_trading_pnl of an OPEN trade is its realized part only (no marks
here), and its net figures subtract the commissions of every fill in the trade so far, entry fills included.
Ledger totals sum OPEN and CLOSED trades; INCOMPLETE trades are left out of the totals and named in `reasons`.

Execution revisions: the key is (order_ref; broker_exec_id, or fill_id for rows without one; exec_revision, default 0),
grouped per (order_ref, base id), the same scope store.py supersedes in, so a broker id reused on another order never
drops that other order's fill. The same key counts once; the highest revision of a base id within its order is the
only one counted, whatever the `superseded` flags say, and when that highest revision is itself marked superseded the
group counts nothing. A row without broker_exec_id whose
fill_id has the IB execution id shape (a fill stored before schema v2 that the v2 repair left NULL on a collision) is
keyed by the same split the repair uses (order_state.parse_exec_id, whitespace-stripped), so it falls in one group with
the repaired row of the same execution; on an equal revision the first row (rowid / id, else input order) is kept and
the other is reported in `excluded`. No other fill_id is parsed.
"""

from __future__ import annotations

from decimal import Decimal

from . import commission as cm
from . import order_state, settings
from . import trades as trades_mod

BROKER_PAPER_LEDGER = "BROKER_PAPER_LEDGER"
OBSERVED_STRATEGY_LEDGER = "OBSERVED_STRATEGY_LEDGER"
COUNTERFACTUAL_LEDGER = "COUNTERFACTUAL_LEDGER"
DEFAULT_LEDGER = OBSERVED_STRATEGY_LEDGER

LIVE_SOURCE_MODE = "live"

# exclusion / anomaly reasons
SIMULATED_ROW = "SIMULATED_ROW_IN_REAL_LEDGER"
BAD_REVISION = "BAD_EXEC_REVISION"
CONFLICTING_DUPLICATE = "CONFLICTING_DUPLICATE_EXECUTION"
LATEST_REVISION_SUPERSEDED = "LATEST_REVISION_MARKED_SUPERSEDED"
SUPERSEDED_REVISION = "SUPERSEDED_REVISION"
BAD_FILL = "BAD_FILL_VALUES"
DUPLICATE_LEGACY_EXECUTION = "DUPLICATE_LEGACY_EXECUTION_ROW"
ORDER_NOT_FOUND = "ORDER_NOT_FOUND"
NOT_LIVE_ORDER = "ORDER_SOURCE_MODE_NOT_LIVE"
ORDER_FILL_MISMATCH = "ORDER_FILL_SYMBOL_OR_ACTION_MISMATCH"
NOT_APPLIED = "SIMULATED_EXIT_NOT_APPLIED"
DECISION_UTC_MISSING = "DECISION_UTC_MISSING"
DECISION_AFTER_FILL = "DECISION_UTC_AFTER_FILL_UTC"
BAD_SIMULATED_ROW = "BAD_SIMULATED_ROW_VALUES"

SIMULATED_LABEL = trades_mod.BACKFILL_LABEL

_ZERO = Decimal(0)
_CONTENT_KEYS = ("symbol", "action", "filled_qty", "fill_price")


def _is_simulated(fill: dict) -> bool:
    fid = str(fill.get("fill_id") or "")
    ref = str(fill.get("order_ref") or "")
    return bool(fill.get("simulated")) or fid.startswith("bf:") or ref.startswith("backfill:")


def _truthy(val) -> bool:
    if isinstance(val, str):
        return val.strip() not in ("", "0", "false", "False")
    return bool(val)


def _revision(val) -> int | None:
    if val is None or val == "":
        return 0
    try:
        rev = int(str(val).strip())
    except (TypeError, ValueError):
        return None
    return rev if rev >= 0 else None


def _content(fill: dict) -> tuple:
    out = []
    for k in _CONTENT_KEYS:
        v = fill.get(k)
        d = cm.to_decimal(v) if k in ("filled_qty", "fill_price") else None
        out.append(d if d is not None else (str(v).upper() if v is not None else None))
    return tuple(out)


def _excluded(reason: str, row: dict, **extra) -> dict:
    return {"reason": reason, "fill_id": row.get("fill_id"), "id": row.get("id"), "order_ref": row.get("order_ref"), **extra}


def _valid_values(fill: dict) -> bool:
    qty = cm.to_decimal(fill.get("filled_qty"))
    price = cm.to_decimal(fill.get("fill_price"))
    return (
        qty is not None
        and qty > 0
        and qty == qty.to_integral_value()
        and price is not None
        and price > 0
        and str(fill.get("action") or "") in ("BUY", "SELL")
        and bool(fill.get("symbol"))
    )


def _exec_key(row: dict) -> tuple[str, int | None, bool]:
    """(base, revision, parsed_from_fill_id). A row without broker_exec_id whose fill_id has the IB execution id shape
    is keyed by the split the v2 repair uses, so it groups with the repaired row of the same execution."""
    if not str(row.get("broker_exec_id") or "").strip():
        parsed = order_state.parse_exec_id(row.get("fill_id"))
        if parsed is not None:
            return parsed[0], parsed[1], True
    return str(row.get("broker_exec_id") or row.get("fill_id") or ""), _revision(row.get("exec_revision")), False


def _row_order(row: dict, pos: int) -> tuple[int, int]:
    """Storage order of a row: its rowid / id when the caller passed one, else its position in the input."""
    for k in ("rowid", "id"):
        try:
            return (0, int(row[k]))
        except (KeyError, TypeError, ValueError):
            continue
    return (1, pos)


def latest_revisions(fills: list[dict], *, max_commission: Decimal = cm.DEFAULT_MAX_COMMISSION) -> tuple[list[dict], list[dict]]:
    """(counted fills, excluded rows). Counted fills are copies carrying commission_status and the classification
    used by commission.pnl_figures; simulated rows never pass."""
    excluded: list[dict] = []
    groups: dict[tuple[str, str], dict[int, dict]] = {}  # (order_ref, base id) -> {revision: row}
    meta: dict[tuple[str, str, int], tuple[tuple[int, int], bool]] = {}
    for pos, row in sorted(enumerate(fills), key=lambda t: str(t[1].get("fill_id") or "")):
        if _is_simulated(row):
            excluded.append(_excluded(SIMULATED_ROW, row))
            continue
        base, rev, legacy = _exec_key(row)
        if rev is None:
            excluded.append(_excluded(BAD_REVISION, row))
            continue
        if not base:
            excluded.append(_excluded(BAD_FILL, row))
            continue
        ref = str(row.get("order_ref") or "")
        revs = groups.setdefault((ref, base), {})
        first = revs.get(rev)
        if first is None:
            revs[rev] = row
            meta[(ref, base, rev)] = (_row_order(row, pos), legacy)
        elif legacy or meta[(ref, base, rev)][1]:
            # a legacy row and another row of the same execution: keep the first stored, report the other
            first_order, _ = meta[(ref, base, rev)]
            mine = _row_order(row, pos)
            keep, drop = (first, row) if first_order <= mine else (row, first)
            if keep is row:
                revs[rev] = row
                meta[(ref, base, rev)] = (mine, legacy)
            reason = CONFLICTING_DUPLICATE if _content(first) != _content(row) else DUPLICATE_LEGACY_EXECUTION
            excluded.append(_excluded(reason, drop, kept_fill_id=keep.get("fill_id"), broker_exec_id=base, exec_revision=rev))
        elif _content(first) != _content(row):
            excluded.append(_excluded(CONFLICTING_DUPLICATE, row, kept_fill_id=first.get("fill_id"), exec_revision=rev))
        # an identical repeat of (base, revision) is the same execution: counted once, nothing to report
    counted: list[dict] = []
    for (_ref, base), revs in groups.items():
        top = max(revs)
        for rev, row in revs.items():
            if rev != top:
                excluded.append(_excluded(SUPERSEDED_REVISION, row, broker_exec_id=base, exec_revision=rev))
        row = revs[top]
        if _truthy(row.get("superseded")):
            excluded.append(_excluded(LATEST_REVISION_SUPERSEDED, row, broker_exec_id=base, exec_revision=top))
            continue
        if not _valid_values(row):
            excluded.append(_excluded(BAD_FILL, row))
            continue
        status, amount = cm.classify_stored(row, max_commission=max_commission)
        counted.append(
            {
                **row,
                "broker_exec_id": base,
                "exec_revision": top,
                "filled_qty": int(cm.to_decimal(row["filled_qty"])),
                "commission_status": status,
                "_commission_status": status,
                "_commission_amount": amount,
            }
        )
    counted.sort(key=lambda f: str(f.get("fill_id") or ""))
    return counted, excluded


def _public_fill(fill: dict) -> dict:
    # rowid (store.list_fills_raw) is storage order for the tie-break only, not part of the published fill
    return {k: v for k, v in fill.items() if not k.startswith("_") and k != "rowid"} | {"commission_amount": fill.get("_commission_amount")}


def _ledger(name: str, fills: list[dict], excluded: list[dict], model: cm.EstimateModel | None, **extra) -> dict:
    good, bad_time = trades_mod.split_fills(fills)
    # commission estimate: once per order over the whole ledger, then shared by the trades its fills fall in
    shares = cm.allocate_order_estimates(good, model)
    good = [{**f, "_estimate_share": s} if s is not None else f for f, s in zip(good, shares, strict=True)]
    entries: list[dict] = []
    for t in trades_mod._walk(good):
        row = t.serialize(None)
        gross = None if row["status"] == "INCOMPLETE" else row.raw["realized"]
        figures = cm.pnl_figures(gross, t.fills, model)
        entries.append(
            {
                "ledger": name,
                "trade_id": row["trade_id"],
                "symbol": row["symbol"],
                "status": row["status"],
                "opened_utc": row["opened_utc"],
                "closed_utc": row["closed_utc"],
                "open_qty": row["open_qty"],
                "bought_qty": row["bought_qty"],
                "sold_qty": row["sold_qty"],
                "gross_basis": "realized_only" if row["status"] == "OPEN" else "round_trip",
                "simulated": any(f.get("simulated") for f in t.fills),
                "legs": row["legs"],
                "reasons": row["reasons"],
                "fills": [_public_fill(f) for f in t.fills],
                **figures,
            }
        )
    entries.sort(key=lambda e: (settings.parse_utc(e["opened_utc"]), e["trade_id"]))
    counted = [e for e in entries if e["status"] != "INCOMPLETE"]
    totals = cm.sum_figures(counted)
    reasons: list[str] = []
    if len(counted) != len(entries):
        reasons.append(trades_mod.SELL_EXCEEDS_POSITION)
    if bad_time:
        reasons.append(trades_mod.BAD_FILL_TIME)
    totals |= {
        "ledger": name,
        "trade_count": len(entries),
        "trades_in_totals": len(counted),
        "incomplete_count": len(entries) - len(counted),
        "bad_fill_time_count": bad_time,
        "reasons": reasons,
    }
    return {
        "ledger": name,
        "default": name == DEFAULT_LEDGER,
        "counterfactual": name == COUNTERFACTUAL_LEDGER,
        "entries": entries,
        "fills": [_public_fill(f) for f in fills],
        "totals": totals,
        "excluded": excluded,
        "commission_model": model.label() if model is not None else None,
        **extra,
    }


def build_broker_ledger(fills: list[dict], *, model: cm.EstimateModel | None = None) -> dict:
    """BROKER_PAPER_LEDGER from raw order_fills rows (unfiltered)."""
    counted, excluded = latest_revisions(fills)
    return _ledger(BROKER_PAPER_LEDGER, counted, excluded, model)


def _observed_fills(orders: list[dict], fills: list[dict]) -> tuple[list[dict], list[dict]]:
    counted, excluded = latest_revisions(fills)
    by_ref = {str(o.get("order_ref")): o for o in orders if o.get("order_ref")}
    kept: list[dict] = []
    for fill in counted:
        order = by_ref.get(str(fill.get("order_ref") or ""))
        if order is None:
            excluded.append(_excluded(ORDER_NOT_FOUND, fill))
            continue
        if order.get("source_mode") != LIVE_SOURCE_MODE:
            excluded.append(_excluded(NOT_LIVE_ORDER, fill, source_mode=order.get("source_mode")))
            continue
        if str(order.get("symbol") or "").upper() != str(fill["symbol"]).upper() or str(order.get("action") or "") != fill["action"]:
            excluded.append(_excluded(ORDER_FILL_MISMATCH, fill))
            continue
        kept.append(fill)
    return kept, excluded


def build_observed_ledger(orders: list[dict], fills: list[dict], *, model: cm.EstimateModel | None = None) -> dict:
    """OBSERVED_STRATEGY_LEDGER (the default): fills of orders whose source_mode is exactly "live"."""
    kept, excluded = _observed_fills(orders, fills)
    return _ledger(OBSERVED_STRATEGY_LEDGER, kept, excluded, model)


def _usable_exits(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    usable: list[dict] = []
    excluded: list[dict] = []
    for row in rows:
        if row.get("status") != "APPLIED":
            excluded.append(_excluded(NOT_APPLIED, row, status=row.get("status")))
            continue
        qty = cm.to_decimal(row.get("quantity"))
        price = cm.to_decimal(row.get("fill_price"))
        try:
            fill_t = settings.parse_utc(row["fill_utc"])
        except (KeyError, TypeError, ValueError):
            fill_t = None
        if fill_t is None or qty is None or qty <= 0 or qty != qty.to_integral_value() or price is None or price <= 0:
            excluded.append(_excluded(BAD_SIMULATED_ROW, row))
            continue
        if not row.get("decision_utc"):
            excluded.append(_excluded(DECISION_UTC_MISSING, row))
            continue
        try:
            decision_t = settings.parse_utc(row["decision_utc"])
        except (TypeError, ValueError):
            excluded.append(_excluded(DECISION_UTC_MISSING, row))
            continue
        if decision_t > fill_t:
            excluded.append(_excluded(DECISION_AFTER_FILL, row, decision_utc=row["decision_utc"], fill_utc=row["fill_utc"]))
            continue
        usable.append(row)
    return usable, excluded


def build_counterfactual_ledger(
    orders: list[dict],
    fills: list[dict],
    downtime_exits: list[dict],
    *,
    model: cm.EstimateModel | None = None,
) -> dict:
    """COUNTERFACTUAL_LEDGER: OBSERVED plus APPLIED simulated exits whose decision_utc <= fill_utc (others excluded and
    reported). A real SELL shortened by apply_backfill keeps a pro-rated share of its REPORTED commission; simulated
    fills have no broker commission (UNAVAILABLE)."""
    kept, excluded = _observed_fills(orders, fills)
    usable, bad_rows = _usable_exits(downtime_exits)
    excluded.extend(bad_rows)
    order_created = {str(o["order_ref"]): o["created_utc"] for o in orders if o.get("order_ref") and o.get("created_utc")}
    counted, _, _ = trades_mod.apply_backfill(kept, usable, None, order_created=order_created)
    originals = {f["fill_id"]: f for f in kept}
    rows_by_key = {f"bf:{r['id']}": r for r in usable}
    out: list[dict] = []
    for fill in counted:
        if fill.get("simulated"):
            row = rows_by_key.get(fill["fill_id"], {})
            out.append(
                {
                    **fill,
                    "label": SIMULATED_LABEL,
                    "decision_utc": row.get("decision_utc"),
                    "outage_id": row.get("outage_id"),
                    "commission_status": cm.UNAVAILABLE,
                    "_commission_status": cm.UNAVAILABLE,
                    "_commission_amount": None,
                }
            )
            continue
        orig = originals.get(fill["fill_id"])
        if orig is not None and fill["filled_qty"] != orig["filled_qty"] and orig.get("_commission_amount") is not None:
            share = Decimal(fill["filled_qty"]) / Decimal(orig["filled_qty"])
            fill = {**fill, "_commission_amount": orig["_commission_amount"] * share, "shortened_by_simulation": True}
        out.append(fill)
    return _ledger(
        COUNTERFACTUAL_LEDGER,
        out,
        excluded,
        model,
        simulated_exit_ids=[r["id"] for r in usable],
        label=SIMULATED_LABEL,
    )


# ---- reconciliation helpers ----


def implied_positions(broker_ledger: dict) -> dict[str, Decimal]:
    """Symbol -> signed sum (BUY +, SELL -) over every counted BROKER fill, unparseable fill times included."""
    if broker_ledger.get("ledger") != BROKER_PAPER_LEDGER:
        raise ValueError("implied_positions needs the BROKER_PAPER_LEDGER")
    out: dict[str, Decimal] = {}
    for fill in broker_ledger["fills"]:
        sym = str(fill["symbol"]).upper()
        qty = Decimal(fill["filled_qty"])
        out[sym] = out.get(sym, _ZERO) + (qty if fill["action"] == "BUY" else -qty)
    return out


def compare_positions(implied: dict[str, Decimal], broker_positions: dict, symbols: list[str] | None = None) -> list[dict]:
    """Mismatches between implied and broker-reported positions (a missing symbol is 0; an unparseable broker value is
    always a mismatch). symbols: limit to these (e.g. the desk's symbols); default the union of both sides."""
    broker = {str(k).upper(): v for k, v in broker_positions.items()}
    imp = {str(k).upper(): v for k, v in implied.items()}
    names = sorted({s.upper() for s in symbols} if symbols is not None else set(imp) | set(broker))
    out: list[dict] = []
    for sym in names:
        want = imp.get(sym, _ZERO)
        raw = broker.get(sym, 0)
        have = cm.to_decimal(raw)
        if have is None or have != want:
            out.append({"symbol": sym, "implied_qty": want, "broker_qty": have, "broker_raw": None if have is not None else raw})
    return out
