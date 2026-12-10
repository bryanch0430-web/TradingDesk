"""Point-in-time historical analogs (multi-day K-line & news events) and past-decision post-mortem scoring.

Strictly point-in-time (zero lookahead):
- Never reads bars after `as_of_date` or news after `as_of_utc`.
- Only computes realized T+1 / T+3 / T+5 forward returns when those closed bars already exist <= `as_of_date`.
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
import statistics
from typing import Sequence

from event_desk import kline, settings
from event_desk.data import Bar


def _cosine_proximity(q: list[float], v: list[float]) -> float:
    nq = math.sqrt(sum(x * x for x in q))
    nv = math.sqrt(sum(x * x for x in v))
    if nq <= 1e-9 or nv <= 1e-9:
        return 0.0
    cos = sum(a * b for a, b in zip(q, v, strict=True)) / (nq * nv)
    l2_mean = math.sqrt(sum((a - b) ** 2 for a, b in zip(q, v, strict=True)) / len(q))
    prox = 1.0 / (1.0 + l2_mean)
    return round(0.65 * max(-1.0, min(1.0, cos)) + 0.35 * prox, 3)


def _feature_vector(bars: Sequence[Bar], idx: int, window: int) -> list[float] | None:
    if idx < max(20, window):
        return None
    closes = [float(b.c) for b in bars[: idx + 1]]
    vols = [float(b.v) for b in bars[: idx + 1]]
    c_now = closes[-1]
    if c_now <= 0:
        return None

    # 20d daily return volatility for regime-comparable normalization
    rets20 = [
        (closes[t] / closes[t - 1] - 1.0) * 100.0
        for t in range(len(closes) - 20, len(closes))
        if closes[t - 1] > 0
    ]
    if len(rets20) < 10:
        return None
    sigma = max(0.25, statistics.pstdev(rets20))

    seq: list[float] = []
    for t in range(len(closes) - window, len(closes)):
        prev = closes[t - 1]
        r = ((closes[t] / prev - 1.0) * 100.0) / sigma if prev > 0 else 0.0
        seq.append(max(-4.0, min(4.0, r)))

    sma20 = sum(closes[-20:]) / 20.0
    dist20 = ((c_now / sma20 - 1.0) * 10.0) if sma20 > 0 else 0.0
    rsi_val = kline.rsi([b.c for b in bars[: idx + 1]])
    rsi_scaled = ((float(rsi_val) - 50.0) / 15.0) if rsi_val is not None else 0.0
    vol_avg = sum(vols[-21:-1]) / 20.0 if len(vols) >= 21 else 0.0
    vol_ratio = (vols[-1] / vol_avg) if vol_avg > 0 else 1.0
    vol_feat = min(3.0, math.log1p(max(0.0, vol_ratio)))
    regime_feat = min(5.0, sigma / 2.0)

    return seq + [max(-4.0, min(4.0, dist20)), max(-3.0, min(3.0, rsi_scaled)), vol_feat, regime_feat]


def find_kline_analogs(
    bars: Sequence[Bar],
    *,
    symbol: str,
    as_of_date: dt.date,
    window: int = 8,
    top_k: int = 6,
    min_gap_bars: int = 5,
) -> dict:
    """Find historical multi-day price/volume/RSI windows most similar to the current `window` days."""
    sym = symbol.upper()
    pit_bars = [b for b in bars if b.d <= as_of_date]
    n = len(pit_bars)
    min_req = max(window + 25, 35)
    if n < min_req:
        return {
            "symbol": sym,
            "as_of_date": as_of_date.isoformat(),
            "available": False,
            "reason": f"歷史日線僅 {n} 根，需至少 {min_req} 根才可比對相似走勢",
            "sample_count": 0,
            "low_sample_warning": True,
            "matches": [],
        }

    q_vec = _feature_vector(pit_bars, n - 1, window)
    if q_vec is None:
        return {
            "symbol": sym,
            "as_of_date": as_of_date.isoformat(),
            "available": False,
            "reason": "無法建立最新特徵向量",
            "sample_count": 0,
            "low_sample_warning": True,
            "matches": [],
        }

    scored: list[tuple[float, int]] = []
    start_j = max(20, window)
    end_j = n - 1 - 5  # require 5 closed forward bars strictly <= as_of_date
    for j in range(start_j, end_j + 1):
        vec = _feature_vector(pit_bars, j, window)
        if vec is None:
            continue
        scored.append((_cosine_proximity(q_vec, vec), j))
    scored.sort(key=lambda x: x[0], reverse=True)

    picked: list[tuple[float, int]] = []
    for sim, j in scored:
        if any(abs(j - pj) < min_gap_bars for _, pj in picked):
            continue
        picked.append((sim, j))
        if len(picked) >= top_k:
            break

    matches: list[dict] = []
    for sim, j in picked:
        c0 = float(pit_bars[j].c)
        if c0 <= 0:
            continue
        r1 = round((float(pit_bars[j + 1].c) / c0 - 1.0) * 100.0, 2)
        r3 = round((float(pit_bars[j + 3].c) / c0 - 1.0) * 100.0, 2)
        r5 = round((float(pit_bars[j + 5].c) / c0 - 1.0) * 100.0, 2)
        hi5 = max(float(pit_bars[k].h) for k in range(j + 1, j + 6))
        lo5 = min(float(pit_bars[k].lo) for k in range(j + 1, j + 6))
        mfe5 = round((hi5 / c0 - 1.0) * 100.0, 2)
        mae5 = round((lo5 / c0 - 1.0) * 100.0, 2)
        matches.append(
            {
                "match_date": pit_bars[j].d.isoformat(),
                "similarity": sim,
                "close": str(pit_bars[j].c),
                "ret_1d_pct": r1,
                "ret_3d_pct": r3,
                "ret_5d_pct": r5,
                "mfe_5d_pct": mfe5,
                "mae_5d_pct": mae5,
            }
        )

    cnt = len(matches)
    if cnt == 0:
        return {
            "symbol": sym,
            "as_of_date": as_of_date.isoformat(),
            "available": False,
            "reason": "無符合條件之歷史相似窗口",
            "sample_count": 0,
            "low_sample_warning": True,
            "matches": [],
        }

    r1s = [m["ret_1d_pct"] for m in matches]
    r3s = [m["ret_3d_pct"] for m in matches]
    r5s = [m["ret_5d_pct"] for m in matches]
    maes = [m["mae_5d_pct"] for m in matches]
    mfes = [m["mfe_5d_pct"] for m in matches]

    return {
        "symbol": sym,
        "as_of_date": as_of_date.isoformat(),
        "window_days": window,
        "available": True,
        "sample_count": cnt,
        "low_sample_warning": cnt < 5,
        "avg_1d_pct": round(sum(r1s) / cnt, 2),
        "avg_3d_pct": round(sum(r3s) / cnt, 2),
        "median_3d_pct": round(statistics.median(r3s), 2),
        "win_rate_3d_pct": round(sum(1 for x in r3s if x > 0) / cnt * 100.0, 1),
        "avg_5d_pct": round(sum(r5s) / cnt, 2),
        "win_rate_5d_pct": round(sum(1 for x in r5s if x > 0) / cnt * 100.0, 1),
        "avg_mfe_5d_pct": round(sum(mfes) / cnt, 2),
        "avg_mae_5d_pct": round(sum(maes) / cnt, 2),
        "worst_mae_5d_pct": round(min(maes), 2),
        "matches": matches,
    }


def _anchor_index_for_timestamp(bars: Sequence[Bar], ts_iso: str) -> int | None:
    if not bars or not ts_iso:
        return None
    ts = settings.parse_utc(ts_iso).astimezone(settings.NY)
    ev_date = ts.date()
    dates = [b.d for b in bars]
    if ts.hour >= 16:
        # After regular close: baseline is close on ev_date (or most recent prior close)
        idx = bisect.bisect_right(dates, ev_date) - 1
    else:
        # Before/during session: baseline is prior trading day's close
        idx = bisect.bisect_left(dates, ev_date) - 1
    return idx if 0 <= idx < len(bars) else None


def find_event_analogs(
    store,
    market_data,
    symbol: str,
    *,
    as_of_utc: dt.datetime,
    query: str = "",
    hours: int = 24 * 180,
    top_k: int = 8,
) -> dict:
    """Find historical news matching query/symbol <= as_of_utc and compute realized post-news ETF returns."""
    sym = symbol.upper()
    as_of_ny_date = as_of_utc.astimezone(settings.NY).date()
    bars = market_data.get_daily_bars(sym, as_of_date=as_of_ny_date)
    items = store.query_news_pit(
        as_of_utc=as_of_utc,
        query=query,
        symbol="" if query.strip() else sym,
        hours=hours,
        limit=80,
    )

    seen_dates: set[str] = set()
    matches: list[dict] = []
    for it in items:
        ts_ref = it.get("published_utc") or it.get("received_utc")
        base_idx = _anchor_index_for_timestamp(bars, ts_ref)
        if base_idx is None or base_idx + 1 >= len(bars):
            continue  # no closed forward bar yet <= as_of_ny_date
        base_date = bars[base_idx].d.isoformat()
        if base_date in seen_dates:
            continue
        seen_dates.add(base_date)
        c0 = float(bars[base_idx].c)
        if c0 <= 0:
            continue
        r1 = round((float(bars[base_idx + 1].c) / c0 - 1.0) * 100.0, 2)
        r3 = round((float(bars[base_idx + 3].c) / c0 - 1.0) * 100.0, 2) if base_idx + 3 < len(bars) else None
        r5 = round((float(bars[base_idx + 5].c) / c0 - 1.0) * 100.0, 2) if base_idx + 5 < len(bars) else None
        matches.append(
            {
                "news_id": it["id"],
                "published_utc": it.get("published_utc"),
                "source": it.get("source"),
                "title": it.get("title"),
                "anchor_date": base_date,
                "ret_1d_pct": r1,
                "ret_3d_pct": r3,
                "ret_5d_pct": r5,
            }
        )
        if len(matches) >= top_k:
            break

    cnt = len(matches)
    r1s = [m["ret_1d_pct"] for m in matches if m["ret_1d_pct"] is not None]
    r3s = [m["ret_3d_pct"] for m in matches if m["ret_3d_pct"] is not None]
    r5s = [m["ret_5d_pct"] for m in matches if m["ret_5d_pct"] is not None]

    return {
        "symbol": sym,
        "query": query,
        "as_of_utc": as_of_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        "available": cnt > 0,
        "sample_count": cnt,
        "low_sample_warning": cnt < 5,
        "avg_1d_pct": round(sum(r1s) / len(r1s), 2) if r1s else None,
        "avg_3d_pct": round(sum(r3s) / len(r3s), 2) if r3s else None,
        "win_rate_3d_pct": round(sum(1 for x in r3s if x > 0) / len(r3s) * 100.0, 1) if r3s else None,
        "avg_5d_pct": round(sum(r5s) / len(r5s), 2) if r5s else None,
        "matches": matches,
    }


MIN_VERDICT_THRESHOLD_PCT = 2.0
_VERDICT_VOL_WINDOW = 20


def _decision_anchor_index(bars: Sequence[Bar], ts_iso: str) -> int | None:
    """Index of the daily close a past decision is scored from.

    Unlike `_anchor_index_for_timestamp` (news analogs), an in-session decision on trading day D is anchored to
    D's close, so T+1 does not credit the decision with D's move that was already visible before it was made.
    Pre-market decisions keep the prior close. Returns None while D's bar is not available yet.
    """
    if not bars or not ts_iso:
        return None
    ts = settings.parse_utc(ts_iso).astimezone(settings.NY)
    ev_date = ts.date()
    dates = [b.d for b in bars]
    pos = bisect.bisect_left(dates, ev_date)
    if (ts.hour, ts.minute) < (9, 30):
        return pos - 1 if pos - 1 >= 0 else None
    if pos < len(dates) and dates[pos] == ev_date:
        return pos
    if pos < len(dates):
        # A later bar exists but none on ev_date: ev_date was not a trading day, so the last close before it applies.
        return pos - 1 if pos - 1 >= 0 else None
    return None


def _daily_vol_pct(bars: Sequence[Bar], idx: int, window: int = _VERDICT_VOL_WINDOW) -> float | None:
    """Population stdev (%) of daily close-to-close returns over `window` returns ending at idx (point-in-time)."""
    if idx < window:
        return None
    closes = [bars[i].c for i in range(idx - window, idx + 1)]
    if any(c <= 0 for c in closes):
        return None
    rets = [float(closes[i] / closes[i - 1] - 1) for i in range(1, len(closes))]
    return statistics.pstdev(rets) * 100.0


def score_past_decisions(past_runs: list[dict], market_data, *, as_of_date: dt.date) -> dict:
    """Attach realized T+1 / T+3 post-decision ETF returns (strictly <= as_of_date) to past research runs.

    HOLD verdicts use a symmetric threshold: max(2%, 1 x 20d daily vol x sqrt(horizon days)), so normal 3x-ETF
    noise is NEUTRAL_HOLD rather than MISSED_OPPORTUNITY / GOOD_AVOID.
    """
    bars_cache: dict[str, list[Bar]] = {}
    scored_buys = 0
    buy_wins = 0
    good_avoids = 0
    missed_opps = 0
    enriched: list[dict] = []

    for run in past_runs:
        decs_out: list[dict] = []
        for d in run.get("decisions") or []:
            sym = str(d.get("symbol") or "").upper()
            act = str(d.get("action") or "HOLD").upper()
            if sym not in bars_cache:
                bars_cache[sym] = market_data.get_daily_bars(sym, as_of_date=as_of_date)
            bars = bars_cache[sym]
            base_idx = _decision_anchor_index(bars, run.get("started_utc") or "")
            r1 = None
            r3 = None
            threshold = None
            verdict = "PENDING_CLOSE"
            if base_idx is not None and bars[base_idx].c > 0:
                c0 = bars[base_idx].c
                if base_idx + 1 < len(bars):
                    r1 = round(float((bars[base_idx + 1].c / c0 - 1) * 100), 2)
                if base_idx + 3 < len(bars):
                    r3 = round(float((bars[base_idx + 3].c / c0 - 1) * 100), 2)
            ref_r = r3 if r3 is not None else r1
            if ref_r is not None:
                vol = _daily_vol_pct(bars, base_idx)
                horizon = 3 if r3 is not None else 1
                threshold = round(max(MIN_VERDICT_THRESHOLD_PCT, (vol or 0.0) * math.sqrt(horizon)), 2)
                if act == "BUY":
                    scored_buys += 1
                    if ref_r > 0:
                        verdict = "HIT"
                        buy_wins += 1
                    else:
                        verdict = "MISS"
                elif act == "SELL":
                    verdict = "HIT" if ref_r <= 0 else "MISS"
                else:
                    if ref_r >= threshold:
                        verdict = "MISSED_OPPORTUNITY"
                        missed_opps += 1
                    elif ref_r <= -threshold:
                        verdict = "GOOD_AVOID"
                        good_avoids += 1
                    else:
                        verdict = "NEUTRAL_HOLD"

            decs_out.append(
                {
                    **d,
                    "realized_1d_pct": r1,
                    "realized_3d_pct": r3,
                    "threshold_pct": threshold,
                    "verdict": verdict,
                }
            )
        enriched.append({**run, "decisions": decs_out})

    return {
        "as_of_date": as_of_date.isoformat(),
        "summary": {
            "runs_loaded": len(enriched),
            "scored_buys": scored_buys,
            "buy_win_rate_pct": round(buy_wins / scored_buys * 100.0, 1) if scored_buys else None,
            "good_avoids": good_avoids,
            "missed_opportunities": missed_opps,
        },
        "runs": enriched,
    }
