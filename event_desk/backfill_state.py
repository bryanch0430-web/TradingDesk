"""Point-in-time state capture for the downtime exit backfill (paper/testing mode only).

Read-only over the store: it never writes orders, fills or watermarks.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

from . import exits, release_guard, settings
from . import store as store_mod
from .backfill_types import OutageState, PositionState

_EXIT_EVENT_ID = re.compile(r"^ev_exit_(?P<sym>[A-Z0-9.]+)_(?P<reason>[A-Z_]+)_(?P<date>\d{4}-\d{2}-\d{2})$")


def _dec(val: object) -> Decimal:
    try:
        return Decimal(str(val))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def entry_as_of(store: store_mod.DeskStore, symbol: str, as_of_utc: dt.datetime) -> dict | None:
    """Like exits._latest_entry_for_symbol, but only BUY orders already filled at `as_of_utc`."""
    sym = symbol.upper()
    for o in store.list_orders(symbol=sym, limit=50):
        if o["action"] != "BUY" or o["status"] not in ("FILLED", "PARTIALLY_FILLED", "SUBMITTED", "PRE_SUBMITTED"):
            continue
        first_fill = o.get("first_fill_utc")
        if not first_fill or settings.parse_utc(first_fill) > as_of_utc:
            continue
        stop_pct = None
        holding_days = None
        playbook = None
        detail = store.get_research_detail(o["research_id"])
        if detail:
            for dec in detail.get("decisions") or []:
                if str(dec.get("symbol") or "").upper() == sym and dec.get("action") == "BUY":
                    stop_pct = float(dec.get("stop_pct") or 0)
                    holding_days = int(dec.get("holding_days") or 0)
                    playbook = dec.get("playbook")
                    break
        return {
            "order_ref": o["order_ref"],
            "research_id": o["research_id"],
            "entry_utc": first_fill,
            "entry_price": o.get("avg_fill_price") or o.get("decision_ref_price"),
            "stop_pct": stop_pct,
            "holding_days": holding_days,
            "playbook": playbook,
        }
    return None


def _working_sell_qty(store: store_mod.DeskStore, sym: str, snapshot: dict, gap_start: dt.datetime) -> Decimal:
    """Quantity of SELL orders still working at gap start (desk orders plus the snapshot's open orders)."""
    total = Decimal("0")
    seen_refs: set[str] = set()
    for o in store.list_orders(statuses=store_mod.ACTIVE_ORDER_STATUSES, symbol=sym):
        if o.get("action") != "SELL" or settings.parse_utc(o["created_utc"]) > gap_start:
            continue
        seen_refs.add(str(o["order_ref"]))
        total += _dec(o.get("remaining_qty") or o.get("quantity") or 0)
    for o in snapshot.get("open_orders") or []:
        if str(o.get("symbol") or "").upper() != sym or str(o.get("action") or "").upper() != "SELL":
            continue
        if str(o.get("order_ref") or "") in seen_refs:
            continue
        total += _dec(o.get("quantity") or 0)
    return total


def _spent(store: store_mod.DeskStore, symbols: set[str]) -> dict[tuple[str, str, str], dt.datetime]:
    out: dict[tuple[str, str, str], dt.datetime] = {}
    for ev in store.list_events_by_type("POSITION_EXIT"):
        m = _EXIT_EVENT_ID.match(str(ev["event_id"]))
        if m:
            sym, reason, ny_date = m["sym"], m["reason"], m["date"]
        else:
            payload = ev.get("payload") or {}
            sym = str(payload.get("symbol") or (ev.get("symbols") or [""])[0]).upper()
            reason = str(payload.get("reason_code") or "")
            received = settings.parse_utc(ev["received_utc"])
            ny_date = received.astimezone(settings.NY).date().isoformat()
        if sym in symbols and reason:
            out[(sym, reason, ny_date)] = settings.parse_utc(ev["received_utc"])
    return out


def capture_outage_state(
    store: store_mod.DeskStore,
    cfg: dict,
    *,
    gap_start: dt.datetime,
    gap_end: dt.datetime,
    basis: str,
    after_from: dt.datetime | None = None,
) -> OutageState:
    """What the desk held, and its exit plan, just before the outage began.

    after_from: where to look for the first CONNECTED snapshot after the gap (default gap_end). The worker passes the
    reconnect snapshot's time, so a live exit sold after reconnect is not read as a change made during the gap."""
    snapshot = store.last_connected_snapshot_at_or_before(gap_start) or {}
    after = store.first_connected_snapshot_at_or_after(after_from if after_from is not None else gap_end)
    after_qty: dict[str, Decimal] | None = None
    if after is not None:
        after_qty = {}
        for p in after.get("positions") or []:
            if p.get("sec_type") in (None, "", "STK"):
                sym = str(p.get("symbol") or "").upper()
                after_qty[sym] = after_qty.get(sym, Decimal("0")) + _dec(p.get("quantity"))

    default_stop, _tp, inverse_cap_days = exits._exit_params(cfg)
    etf_meta = {e.symbol: e for e in cfg.get("etfs") or []}

    positions: list[PositionState] = []
    stop_at: dict[str, dt.datetime] = {}
    skipped: dict[str, str] = {}

    for p in snapshot.get("positions") or []:
        sym = str(p.get("symbol") or "").upper()
        if p.get("sec_type") not in (None, "", "STK") or sym not in etf_meta or release_guard.is_excluded(sym):
            continue
        qty = _dec(p.get("quantity"))
        if qty <= 0:
            continue

        worked = _working_sell_qty(store, sym, snapshot, gap_start)
        if worked >= qty:
            skipped[sym] = "REAL_SELL_WORKING"
            continue

        fills = [
            settings.parse_utc(f["fill_utc"])
            for f in store.list_fills(sym)
            if gap_start <= settings.parse_utc(f["fill_utc"]) <= gap_end
        ]
        if fills:
            stop_at[sym] = min(fills)
        elif after_qty is not None and after_qty.get(sym, Decimal("0")) < qty:
            skipped[sym] = "REAL_POSITION_CHANGED"
            continue

        entry = entry_as_of(store, sym, gap_start)
        avg_cost_raw = p.get("avg_cost") or (entry["entry_price"] if entry else None)
        avg_cost = _dec(avg_cost_raw) if avg_cost_raw is not None else Decimal("0")
        side = etf_meta[sym].side
        entry_key = str(entry["order_ref"]) if (entry and entry.get("order_ref")) else f"cost:{avg_cost}"
        peak: Decimal | None = None
        wm = store.get_position_watermark_row(sym, entry_key)
        if wm is not None and wm[1] <= gap_start:
            peak = wm[0]
        positions.append(
            PositionState(
                symbol=sym,
                qty=qty - worked,
                avg_cost=avg_cost,
                side=side,
                entry_order_ref=str(entry["order_ref"]) if entry else "",
                entry_research_id=str(entry["research_id"]) if entry else "",
                entry_utc=settings.parse_utc(entry["entry_utc"]) if entry and entry.get("entry_utc") else gap_start,
                stop_pct=exits._effective_stop_pct(entry, default_stop),
                holding_days=exits._max_holding_days(entry, side, inverse_cap_days),
                peak=peak,
            )
        )

    symbols = {p.symbol for p in positions} | set(skipped)
    return OutageState(
        outage_id=f"out_{gap_start.astimezone(dt.timezone.utc):%Y%m%dT%H%M%SZ}",
        gap_start=gap_start,
        gap_end=gap_end,
        basis=basis,
        snapshot=snapshot,
        positions=tuple(positions),
        spent=_spent(store, symbols),
        stop_at=stop_at,
        skipped=skipped,
    )
