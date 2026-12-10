"""Portfolio-level risk view (the "risk manager" lens) for the research prompt.

Pure functions, no I/O except `load_baseline_nav`. Per-symbol caps in risk.py ignore overlap between funds
(SOXL/TECL/UPRO are largely one bet); this module reports theme exposure, rank-correlation clusters, one-day
stress, per-candidate room and drawdown headroom. Bars must already be limited to dates <= as_of (no look-ahead here).
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Sequence

from event_desk.data import Bar
from event_desk.settings import side_sign

STRESS_MOVES = (-5.0, -3.0, 3.0, 5.0)
CLUSTER_CORR = 0.8
EXTREME_RET = 0.25
MIN_RETURNS = 20
MIN_PAIR_OBS = 10


def load_baseline_nav(path) -> float | None:
    """Read net_liquidation from paper_baseline.json (read-only). None when missing or unreadable."""
    try:
        p = Path(path)
        if not p.exists():
            return None
        v = float(json.loads(p.read_text(encoding="utf-8"))["net_liquidation"])
        return v if v > 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _returns(bars: Sequence[Bar], lookback: int) -> dict[dt.date, float]:
    """Close-to-close returns keyed by date for the last `lookback` returns."""
    bs = sorted(bars, key=lambda b: b.d)[-(lookback + 1) :]
    out: dict[dt.date, float] = {}
    for a, b in zip(bs, bs[1:], strict=False):
        pa = float(a.c)
        if pa > 0:
            out[b.d] = float(b.c) / pa - 1.0
    return out


def _ranks(xs: Sequence[float]) -> list[float]:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    ranks = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _pearson(x: Sequence[float], y: Sequence[float]) -> float | None:
    n = len(x)
    if n < 2:
        return None
    mx, my = sum(x) / n, sum(y) / n
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(x, y, strict=True)) / math.sqrt(sxx * syy)


def spearman(r1: dict[dt.date, float], r2: dict[dt.date, float]) -> float | None:
    """Spearman rank correlation over the dates both series share (None if too few)."""
    dates = sorted(set(r1) & set(r2))
    if len(dates) < MIN_PAIR_OBS:
        return None
    return _pearson(_ranks([r1[d] for d in dates]), _ranks([r2[d] for d in dates]))


def _daily_vol_pct(rets: dict[dt.date, float]) -> float | None:
    v = list(rets.values())
    if len(v) < 2:
        return None
    m = sum(v) / len(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) * 100.0


def _f(x) -> float | None:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _sgn(side: str) -> int:
    return side_sign(side)  # desk.toml sides are LONG / SHORT


def summarize(result: dict) -> str:
    """One line (<= 200 chars) for the tool log."""
    if not result or not result.get("available"):
        return f"portfolio_risk unavailable: {(result or {}).get('reason', 'unknown')}"[:200]
    parts = [f"nav={result.get('nav')}", f"held={len(result.get('positions') or [])}"]
    th = result.get("by_theme") or []
    if th:
        top = max(th, key=lambda t: abs(t["net_eff_pct"]))
        parts.append(f"top_theme={top['theme']}:{top['net_eff_pct']:+.0f}%eff")
    cl = result.get("clusters") or []
    if cl:
        c = max(cl, key=lambda g: g["weight_pct"])
        parts.append(f"cluster={'+'.join(c['members'][:4])}@{c['weight_pct']:.0f}%")
    parts.append(f"stress-3%={result.get('stress', {}).get('-3', 0):+.1f}%")
    dd = result.get("drawdown")
    if dd:
        parts.append(f"dd={dd['dd_pct']:.1f}% room={dd['room_to_stop_pct']:.1f}%")
    nw = len(result.get("data_warnings") or [])
    if nw:
        parts.append(f"warn={nw}")
    return " ".join(parts)[:200]


def portfolio_risk(
    holdings_snapshot: dict,
    etfs: list,
    bars_by_symbol: dict,
    candidates: list[str],
    cfg: dict,
    baseline_nav: float | None = None,
    lookback: int = 60,
) -> dict:
    """Book-level exposure, correlation clusters, stress and candidate room. Never raises on missing data."""
    try:
        return _portfolio_risk(holdings_snapshot, etfs, bars_by_symbol, candidates, cfg, baseline_nav, lookback)
    except Exception as exc:  # fail soft: the prompt must never break on this view
        return {"available": False, "reason": f"portfolio_risk error: {type(exc).__name__}: {exc}"[:160]}


def _portfolio_risk(snap, etfs, bars_by_symbol, candidates, cfg, baseline_nav, lookback) -> dict:
    snap = snap or {}
    cfg = cfg or {}
    max_pos = float(cfg.get("llm", {}).get("max_position_pct", 25))
    target_risk = float(cfg.get("profitability", {}).get("target_daily_risk_pct", 0.75))
    max_dd = float(cfg.get("execution", {}).get("max_drawdown_pct", 30))
    thr = float(cfg.get("portfolio_risk", {}).get("cluster_corr", CLUSTER_CORR))

    nav = _f((snap.get("values") or {}).get("NetLiquidation"))
    if not nav or nav <= 0:
        return {"available": False, "reason": "no NetLiquidation in snapshot (broker unavailable?)"}

    meta = {e.symbol: e for e in etfs}
    warnings: list[str] = []
    rets: dict[str, dict[dt.date, float]] = {}

    def get_rets(sym: str) -> dict[dt.date, float]:
        if sym not in rets:
            rets[sym] = _returns(bars_by_symbol.get(sym) or [], lookback)
        return rets[sym]

    positions = []
    for p in snap.get("positions") or []:
        sym = p.get("symbol")
        qty = _f(p.get("quantity"))
        if not sym or not qty:
            continue
        mv = _f(p.get("market_value"))
        if mv is None:
            bs = bars_by_symbol.get(sym) or []
            if not bs:
                warnings.append(f"{sym}: held but no bars/market value, excluded from exposure")
                continue
            mv = qty * float(sorted(bs, key=lambda b: b.d)[-1].c)
        e = meta.get(sym)
        if e is None:
            warnings.append(f"{sym}: held but not in the desk universe, treated as 1x bull theme 'other'")
        lev, side, theme = (e.leverage, e.side, e.theme) if e else (1, "bull", "other")
        w = mv / nav * 100.0
        positions.append(
            {"symbol": sym, "theme": theme, "weight_pct": round(w, 2), "eff_pct": round(w * lev * _sgn(side), 2), "_lev": lev, "_sgn": _sgn(side)}
        )

    themes: dict[str, dict] = {}
    for p in positions:
        t = themes.setdefault(p["theme"], {"theme": p["theme"], "net_eff_pct": 0.0, "gross_weight_pct": 0.0})
        t["net_eff_pct"] += p["eff_pct"]
        t["gross_weight_pct"] += p["weight_pct"]
    by_theme = [
        {"theme": t["theme"], "net_eff_pct": round(t["net_eff_pct"], 2), "gross_weight_pct": round(t["gross_weight_pct"], 2)}
        for t in sorted(themes.values(), key=lambda t: -abs(t["net_eff_pct"]))
    ]

    # one-day stress: ETF move ~ leverage * side * underlying move (daily compounding ignored)
    def book_stress(move: float, extra: dict[str, float] | None = None) -> float:
        s = sum(p["weight_pct"] * p["_lev"] * p["_sgn"] for p in positions)
        for sym, add in (extra or {}).items():
            e = meta.get(sym)
            if e:
                s += add * e.leverage * _sgn(e.side)
        return s * move / 100.0

    stress = {("-" if m < 0 else "+") + f"{abs(m):g}": round(book_stress(m), 2) for m in STRESS_MOVES}

    held = {p["symbol"]: p for p in positions}
    cands = [c for c in dict.fromkeys(candidates or []) if c in meta]
    universe = list(held) + [c for c in cands if c not in held]

    # data warnings
    for sym in universe:
        r = get_rets(sym)
        if len(r) < MIN_RETURNS:
            warnings.append(f"{sym}: only {len(r)} returns (<{MIN_RETURNS})")
        big = [(d, v) for d, v in r.items() if abs(v) > EXTREME_RET]
        if big:
            d, v = max(big, key=lambda x: abs(x[1]))
            warnings.append(f"{sym}: extreme day {d.isoformat()} {v * 100:+.1f}% (check data; {len(big)} day(s) >25%)")

    # clusters: greedy, every pair in a group must reach the threshold
    corr_cache: dict[tuple[str, str], float | None] = {}

    def corr(a: str, b: str) -> float | None:
        k = (a, b) if a < b else (b, a)
        if k not in corr_cache:
            corr_cache[k] = spearman(get_rets(a), get_rets(b))
        return corr_cache[k]

    groups: list[list[str]] = []
    for sym in universe:
        for g in groups:
            if all((corr(sym, m) or -1.0) >= thr for m in g):
                g.append(sym)
                break
        else:
            groups.append([sym])
    clusters = []
    for g in groups:
        if len(g) < 2:
            continue
        mn = min(corr(a, b) or 0.0 for i, a in enumerate(g) for b in g[i + 1 :])
        clusters.append(
            {
                "members": g,
                "held": [m for m in g if m in held],
                "min_corr": round(mn, 2),
                "weight_pct": round(sum(held[m]["weight_pct"] for m in g if m in held), 2),
            }
        )
    clusters.sort(key=lambda c: -c["weight_pct"])

    # candidate room
    room = []
    for c in cands:
        cur = held[c]["weight_pct"] if c in held else 0.0
        cap_room = max(0.0, max_pos - cur)
        vol = _daily_vol_pct(get_rets(c))
        vt = min(cap_room, target_risk / vol * 100.0) if vol and vol > 0 else cap_room
        best = None
        for h in held:
            if h == c:
                continue
            v = corr(c, h)
            if v is not None and (best is None or v > best["corr"]):
                best = {"symbol": h, "corr": round(v, 2)}
        add = min(cap_room, vt)
        room.append(
            {
                "symbol": c,
                "cap_room_pct": round(cap_room, 2),
                "daily_vol_pct": round(vol, 2) if vol is not None else None,
                "vol_target_max_pct": round(vt, 2),
                "max_corr_to_book": best,
                "stress_m3_if_added": round(book_stress(-3.0, {c: add}), 2),
            }
        )

    out = {
        "available": True,
        "nav": round(nav, 2),
        "positions": [{k: v for k, v in p.items() if not k.startswith("_")} for p in positions],
        "by_theme": by_theme,
        "clusters": clusters,
        "stress": stress,
        "stress_note": "book P&L % of NAV for a one-day underlying move; ETF move ~ leverage x side x move, compounding ignored",
        "candidate_room": room,
        "data_warnings": warnings,
    }
    if baseline_nav and baseline_nav > 0:
        dd = (baseline_nav - nav) / baseline_nav * 100.0
        out["drawdown"] = {"dd_pct": round(dd, 2), "room_to_stop_pct": round(max_dd - dd, 2), "max_drawdown_pct": max_dd}
    return out
