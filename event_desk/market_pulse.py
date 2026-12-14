"""Broad-market pulse ("大市") for the AI preload.

Read-only and point-in-time: index, VIX, credit and sector moves from the stored macro snapshot (yfinance, refreshed
every macro_poll_seconds) plus the S&P 500 intraday trend from the 3x S&P fund's MTF state. It ends in one simple,
explainable risk label. No Nasdaq-100-linked input is ever used (release rule): every symbol passes release_guard.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation

from event_desk import release_guard, settings

INDEXES = ("SPY", "IWM")
SECTORS = ("SMH", "XLF", "XLE", "XBI", "TLT", "HYG", "GLD")
TREND_PROXY = "UPRO"  # 3x S&P 500: its 1H trend stands for the S&P 500 intraday trend
SNAPSHOT_MAX_AGE_MIN = 30  # an older snapshot in RTH is not used for the label
BAR_LAG_DELAYED_MIN = 10  # 5m bars ending this long before as_of count as delayed (IBKR paper has no live subscription)

# Score inputs: each adds +1 (risk-on), -1 (risk-off) or 0. RISK_ON at >= +2, RISK_OFF at <= -2, else MIXED;
# fewer than 2 usable inputs -> UNKNOWN.
SPY_MOVE_PCT = Decimal("0.30")
VIX_MOVE_PCT = Decimal("3.0")
HYG_MOVE_PCT = Decimal("0.15")


def _dec(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None


def _signed(v: Decimal) -> str:
    return f"{v:+.2f}%"


def _chg(benchmarks: dict, sym: str) -> Decimal | None:
    if release_guard.is_excluded(sym):
        return None
    return _dec((benchmarks.get(sym) or {}).get("chg_1d_pct"))


def build(
    snapshot: dict | None,
    sp500_mtf: dict | None,
    *,
    as_of_utc: dt.datetime,
    session: str,
) -> dict:
    """Market pulse dict for the preload. `snapshot` is store.get_macro_snapshot_pit(); `sp500_mtf` is
    mtf.analyze_mtf() for TREND_PROXY (or None)."""
    out: dict = {"available": False, "risk_label": "UNKNOWN", "risk_score": 0, "risk_inputs": []}
    inputs: list[tuple[str, int]] = []

    if snapshot:
        taken = snapshot.get("taken_utc")
        taken_dt = settings.parse_utc(taken) if taken else None
        age_min = round((as_of_utc - taken_dt).total_seconds() / 60, 1) if taken_dt else None
        stale = session == "RTH" and (age_min is None or age_min > SNAPSHOT_MAX_AGE_MIN)
        bm = snapshot.get("benchmarks") or {}
        taken_ny = taken_dt.astimezone(settings.NY) if taken_dt else None
        in_rth = bool(taken_ny and taken_ny.weekday() < 5 and dt.time(9, 30) <= taken_ny.time() < dt.time(16, 0))
        idx = {s: c for s in INDEXES if (c := _chg(bm, s)) is not None}
        sec = {s: c for s in SECTORS if (c := _chg(bm, s)) is not None}
        ranked = sorted(sec.items(), key=lambda kv: kv[1], reverse=True)
        vix = _dec(snapshot.get("vix"))
        vix_chg = _dec((bm.get("^VIX") or {}).get("chg_1d_pct"))
        out.update(
            {
                "available": True,
                "as_of_utc": taken,
                "age_min": age_min,
                "stale": stale,
                # yfinance daily rows: in RTH the last row is today's (move vs the prior close); otherwise the last session
                "chg_basis": "today_vs_prior_close" if in_rth else "last_session",
                "index_chg_pct": {s: str(c) for s, c in idx.items()},
                "vix": str(vix) if vix is not None else None,
                "vix_chg_pct": str(vix_chg) if vix_chg is not None else None,
                "vix_regime": snapshot.get("regime"),
                "sectors_chg_pct": {s: str(c) for s, c in ranked},
                "leaders": [f"{s} {_signed(c)}" for s, c in ranked[:2] if c > 0],
                "laggards": [f"{s} {_signed(c)}" for s, c in ranked[::-1][:2] if c < 0],
            }
        )
        if not stale:
            spy, hyg = idx.get("SPY"), sec.get("HYG")
            if spy is not None:
                inputs.append((f"SPY {_signed(spy)}", 1 if spy >= SPY_MOVE_PCT else -1 if spy <= -SPY_MOVE_PCT else 0))
            if vix_chg is not None:
                inputs.append((f"VIX {_signed(vix_chg)}", 1 if vix_chg <= -VIX_MOVE_PCT else -1 if vix_chg >= VIX_MOVE_PCT else 0))
            if hyg is not None:
                inputs.append((f"HYG {_signed(hyg)}", 1 if hyg >= HYG_MOVE_PCT else -1 if hyg <= -HYG_MOVE_PCT else 0))

    if sp500_mtf and not release_guard.is_excluded(TREND_PROXY):
        tfs = sp500_mtf.get("timeframes") or {}
        h1, m5 = tfs.get("1h") or {}, tfs.get("5m") or {}
        close5, vwap = _dec(m5.get("close")), _dec(m5.get("vwap"))
        lag_min = None
        if m5.get("asof"):
            try:
                bar_end = settings.parse_utc(m5["asof"]) + dt.timedelta(minutes=5)
                lag_min = round(max(0.0, (as_of_utc - bar_end).total_seconds() / 60), 1)
            except (ValueError, TypeError):
                lag_min = None
        out["sp500_trend"] = {
            "proxy": TREND_PROXY,
            "alignment": sp500_mtf.get("alignment"),
            "1d": (tfs.get("1d") or {}).get("bias"),
            "1h": h1.get("bias"),
            "5m": m5.get("bias"),
            "above_5m_vwap": (close5 > vwap) if (close5 is not None and vwap is not None) else None,
            "last_5m_bar": m5.get("asof"),
            "bar_lag_min": lag_min,
            "bars_delayed": bool(sp500_mtf.get("delayed")) or (lag_min is not None and lag_min > BAR_LAG_DELAYED_MIN),
        }
        if h1.get("bias") in ("BULL", "BEAR"):
            inputs.append((f"S&P 1H {h1['bias']}", 1 if h1["bias"] == "BULL" else -1))
        elif h1.get("bias") == "NEUTRAL":
            inputs.append(("S&P 1H NEUTRAL", 0))

    score = sum(v for _, v in inputs)
    out["risk_score"] = score
    out["risk_inputs"] = [f"{name} ({v:+d})" for name, v in inputs]
    if len(inputs) >= 2:
        out["risk_label"] = "RISK_ON" if score >= 2 else "RISK_OFF" if score <= -2 else "MIXED"
    return out
