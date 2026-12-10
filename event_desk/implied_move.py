"""Event implied move (trader view): what the option market prices over a horizon vs recent realized vol.

Pure functions, no I/O. Inputs come from market_intel.fetch_options_sentiment (spot, term, hv20_pct).
Approximation only: ETF-equivalent move = leverage x underlying move; daily-reset compounding is ignored.
"""

from __future__ import annotations

import datetime as dt
import math

_BULL = {"bull", "long", "up", "buy"}
_BEAR = {"bear", "short", "inverse", "down", "sell"}
_IMPACT_RANK = {"HIGH": 2, "MEDIUM": 1, "LOW": 0}


def _unavailable(reason: str) -> dict:
    return {"available": False, "reason": reason}


def _clean_term(term) -> list[tuple[float, float]]:
    """Return [(dte_days, iv_decimal)] sorted by dte, dropping rows with dte<1 or invalid IV."""
    rows: list[tuple[float, float]] = []
    for r in term or []:
        try:
            dte = float(r["dte_days"])
            iv = float(r["atm_iv_pct"]) / 100.0
        except (KeyError, TypeError, ValueError):
            continue
        if dte >= 1 and iv > 0 and math.isfinite(iv):
            rows.append((dte, iv))
    rows.sort(key=lambda x: x[0])
    return rows


def implied_move(
    spot: float | None,
    term: list[dict] | None,
    horizon_days: float,
    leverage: float,
    side: str,
    hv20_pct: float | None = None,
) -> dict:
    """1-sigma move the options price over `horizon_days` (calendar days), underlying and ETF-equivalent."""
    try:
        h = float(horizon_days)
    except (TypeError, ValueError):
        return _unavailable("invalid horizon")
    if not (h > 0) or not math.isfinite(h):
        return _unavailable("invalid horizon")
    pts = _clean_term(term)
    if not pts:
        return _unavailable("no usable ATM IV term structure")
    s = str(side or "").lower()
    sign = -1 if s in _BEAR else 1 if s in _BULL else 0
    if sign == 0:
        return _unavailable(f"unknown side {side!r}")
    try:
        lev = abs(float(leverage))
    except (TypeError, ValueError):
        return _unavailable("invalid leverage")

    flags: list[str] = []
    d0, iv0 = pts[0]
    if h <= d0:
        iv_h = iv0
        if h < d0:
            flags.append("horizon_shorter_than_front_expiry: IV includes non-event days")
    elif h >= pts[-1][0]:
        iv_h = pts[-1][1]
        if h > pts[-1][0]:
            flags.append("horizon_beyond_last_expiry: flat IV extrapolation")
    else:
        for (da, iva), (db, ivb) in zip(pts, pts[1:], strict=False):
            if da <= h <= db:
                wa, wb = iva * iva * da, ivb * ivb * db  # total variance (annualised x dte)
                w = wa + (wb - wa) * (h - da) / (db - da)
                iv_h = math.sqrt(max(w, 0.0) / h)
                break
    if len(pts) == 1:
        flags.append("single_expiry")

    sigma = iv_h * math.sqrt(h / 365.0) * 100.0
    out: dict = {
        "available": True,
        "horizon_days": round(h, 2),
        "iv_horizon_pct": round(iv_h * 100.0, 2),
        "underlying_1sigma_pct": round(sigma, 2),
        "leverage": round(lev, 2),
        "side": "bull" if sign > 0 else "bear",
        "etf_1sigma_abs_pct": round(lev * sigma, 2),
        "etf_pct_if_underlying_up_1sigma": round(sign * lev * sigma, 2),
        "etf_pct_if_underlying_down_1sigma": round(-sign * lev * sigma, 2),
        "note": "ETF move ~= leverage x underlying 1-sigma; daily-reset compounding ignored",
    }
    if spot is not None and float(spot) > 0:
        out["spot"] = round(float(spot), 2)
        out["underlying_1sigma_usd"] = round(float(spot) * sigma / 100.0, 2)
    if len(pts) >= 2:
        out["term_slope_pct"] = round((pts[0][1] - pts[1][1]) * 100.0, 2)  # >0: event premium in the front
    if hv20_pct is not None and float(hv20_pct) > 0:
        hv_sigma = float(hv20_pct) / 100.0 * math.sqrt(h / 365.0) * 100.0
        ratio = sigma / hv_sigma
        out["hv_1sigma_pct"] = round(hv_sigma, 2)
        out["implied_vs_hv"] = round(ratio, 2)
        if ratio >= 1.25:
            out["implied_vs_hv_note"] = "options price a bigger move than recent realized"
        elif ratio <= 0.8:
            out["implied_vs_hv_note"] = "options price a smaller move than recent realized"
        else:
            out["implied_vs_hv_note"] = "options price about the recent realized move"
    if flags:
        out["flags"] = flags
    return out


def next_event_horizon_days(macro_calendar_result: dict | None, now_utc: dt.datetime | None = None) -> float | None:
    """Days until the next event of the highest impact in macro_calendar.upcoming_events() output, else None."""
    events = (macro_calendar_result or {}).get("events") or []
    best = None
    for ev in events:
        try:
            if now_utc is not None and ev.get("time_utc"):
                t = dt.datetime.fromisoformat(str(ev["time_utc"]).replace("Z", "+00:00"))
                hrs = (t - now_utc).total_seconds() / 3600.0
            else:
                hrs = float(ev["hours_until"])
        except (KeyError, TypeError, ValueError):
            continue
        if hrs < 0:
            continue
        key = (-_IMPACT_RANK.get(str(ev.get("impact", "MEDIUM")).upper(), 1), hrs)
        if best is None or key < best[0]:
            best = (key, hrs)
    return round(best[1] / 24.0, 3) if best else None


def summarize(result: dict) -> str:
    """One line (<=200 chars) for prompts."""
    if not result or not result.get("available"):
        return f"implied move unavailable: {(result or {}).get('reason', 'n/a')}"[:200]
    s = (
        f"{result['horizon_days']}d implied 1sigma: underlying +/-{result['underlying_1sigma_pct']}%, "
        f"{result['side']} {result['leverage']}x ETF ~+/-{result['etf_1sigma_abs_pct']}%"
    )
    if "implied_vs_hv" in result:
        s += f"; IV/HV {result['implied_vs_hv']}x"
    if "term_slope_pct" in result:
        s += f"; slope {result['term_slope_pct']:+}"
    if result.get("flags"):
        s += "; " + result["flags"][0].split(":")[0]
    return s[:200]
