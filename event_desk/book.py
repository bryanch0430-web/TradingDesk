"""Holdings (a CSV the user maintains) and the trigger that decides whether the LLM is called."""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation

from event_desk import settings

TEMPLATE = "symbol,quantity,avg_cost,note\nCASH,0,,cash in USD: put the amount in the quantity column\n"
Q = Decimal("0.01")


def load_holdings(path=settings.HOLDINGS) -> tuple[list[dict], bool]:
    """Returns (rows, created). Creates an empty template the first time."""
    created = False
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(TEMPLATE, encoding="utf-8")
        created = True
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            sym = (r.get("symbol") or "").strip().upper()
            if not sym or sym.startswith("#"):
                continue
            try:
                qty = Decimal((r.get("quantity") or "0").strip() or "0")
                cost = Decimal(r["avg_cost"].strip()) if (r.get("avg_cost") or "").strip() else None
            except InvalidOperation:
                raise ValueError(f"holdings.csv: bad number on the {sym} row") from None
            rows.append({"symbol": sym, "quantity": qty, "avg_cost": cost, "note": (r.get("note") or "").strip()})
    return rows, created


def value_holdings(rows: list[dict], last_close: dict[str, Decimal]) -> dict:
    """Mark each position at the last cached close. Symbols without a cached price stay unpriced."""
    out, total, unpriced = [], Decimal(0), []
    for r in rows:
        sym, qty = r["symbol"], r["quantity"]
        if sym == "CASH":
            out.append({"symbol": "CASH", "quantity": str(qty), "value": str(qty.quantize(Q))})
            total += qty
            continue
        px = last_close.get(sym)
        row = {
            "symbol": sym,
            "quantity": str(qty),
            "avg_cost": str(r["avg_cost"]) if r["avg_cost"] is not None else None,
        }
        if px is None:
            unpriced.append(sym)
            row.update(last=None, value=None, pnl=None, pnl_pct=None)
        else:
            val = qty * px
            total += val
            row.update(last=str(px), value=str(val.quantize(Q)))
            if r["avg_cost"] is not None and r["avg_cost"] > 0:
                pnl = (px - r["avg_cost"]) * qty
                row.update(pnl=str(pnl.quantize(Q)), pnl_pct=str(((px / r["avg_cost"] - 1) * 100).quantize(Q)))
            else:
                row.update(pnl=None, pnl_pct=None)
        out.append(row)
    return {"rows": out, "total_priced_value": str(total.quantize(Q)), "unpriced": unpriced}


def trigger(analysis: dict[str, dict], held: set[str], new_news: int, cfg: dict) -> dict:
    """Fire when enough alerts appeared, a held symbol has an alert, or enough news is new."""
    n_alerts = sum(len(a["alerts"]) for a in analysis.values())
    held_hit = sorted(s for s in held if analysis.get(s, {}).get("alerts"))
    reasons = []
    if n_alerts >= cfg["trigger"]["min_alerts"]:
        reasons.append(f"{n_alerts} pattern alerts on the universe")
    if held_hit:
        reasons.append("alert on a held symbol: " + ", ".join(held_hit))
    if new_news >= cfg["trigger"]["min_new_news"]:
        reasons.append(f"{new_news} new news items")
    return {"fire": bool(reasons), "reasons": reasons, "n_alerts": n_alerts}
