"""Point-in-time profitability diagnostics for leveraged ETFs.

Computes:
1. Per-ETF 20-day realized annualized volatility, daily range %, weekly 3x volatility-decay drag,
   and volatility-targeted suggested max position % (never exceeding max_position_pct).
2. Strictly point-in-time (zero lookahead) K-line alert forward-return expectancy across the universe.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import threading
from pathlib import Path
from typing import Sequence

from event_desk import kline, release_guard, settings, vol_forecast
from event_desk.data import Bar
from event_desk.market_data import MarketDataService

CACHE_FILE = settings.DATA / "signal_stats_cache.json"
_CACHE_LOCK = threading.RLock()
_MEM_CACHE: dict[str, dict] = {}
_MAX_MEM_ENTRIES = 32
_MAX_DISK_ENTRIES = 16


# Funds whose forecast was not validated (too little history in the 2020-2025 confirmation): they keep the
# 20-day close-to-close figure for sizing and show no forecast.
FORECAST_EXCLUDED_THEMES = frozenset({"bitcoin", "ethereum"})
_NO_FORECAST = {"vol_fcst_1d_pct": None, "vol_fcst_5d_pct": None, "size_vol_pct": None, "size_vol_source": None}


def forecast_allowed(theme: str | None) -> bool:
    return str(theme or "").strip().lower() not in FORECAST_EXCLUDED_THEMES


def _forecast_vols(bars: Sequence[Bar]) -> tuple[float | None, float | None]:
    """(1-day, 5-day) forecast daily vol in %, or (None, None): needs a full window and must never raise."""
    try:
        if len(bars) < vol_forecast.FULL_WINDOW:
            return None, None
        v1, v5 = vol_forecast.forecast_variance(bars, 1), vol_forecast.forecast_variance(bars, 5)
        if not v1 or not v5 or not (math.isfinite(v1) and math.isfinite(v5)):
            return None, None
        return math.sqrt(v1) * 100.0, math.sqrt(v5) * 100.0
    except Exception:
        return None, None


def clear_cache() -> None:
    """Clear in-memory signal stats cache (useful for tests)."""
    with _CACHE_LOCK:
        _MEM_CACHE.clear()


def symbol_vol_profile(
    bars: Sequence[Bar],
    leverage: int,
    side: str,
    *,
    max_position_pct: int = 25,
    target_daily_risk_pct: float = 0.75,
    use_forecast: bool = False,
) -> dict:
    """Compute realized volatility, decay drag, and risk-parity suggested size % up to last bar.

    use_forecast: also compute the vol_forecast 1-day / 5-day daily vol. The suggested size then uses the HIGHER
    of the 20-day close-to-close vol and the 1-day forecast, so the forecast can shrink a size and never enlarge
    it. Vol and decay figures themselves are unchanged."""
    if len(bars) < 21:
        return {
            "ann_vol_pct": None,
            "daily_vol_pct": None,
            "avg_range_20d_pct": None,
            "est_weekly_decay_pct": None,
            "est_daily_decay_pct": None,
            "est_3d_decay_pct": None,
            "suggested_max_pct": min(max_position_pct, 10),
            **_NO_FORECAST,
        }

    recent = bars[-21:]
    rets = []
    for i in range(1, len(recent)):
        prev_c = float(recent[i - 1].c)
        cur_c = float(recent[i].c)
        if prev_c > 0:
            rets.append(cur_c / prev_c - 1.0)
    if not rets:
        return {
            "ann_vol_pct": None,
            "daily_vol_pct": None,
            "avg_range_20d_pct": None,
            "est_weekly_decay_pct": None,
            "est_daily_decay_pct": None,
            "est_3d_decay_pct": None,
            "suggested_max_pct": min(max_position_pct, 10),
            **_NO_FORECAST,
        }

    mean_r = sum(rets) / len(rets)
    var_daily = sum((r - mean_r) ** 2 for r in rets) / max(1, len(rets) - 1)
    sigma_daily = math.sqrt(var_daily)
    daily_vol_pct = sigma_daily * 100.0
    ann_vol_pct = daily_vol_pct * math.sqrt(252.0)

    ranges = [float(b.h - b.lo) / float(b.c) * 100.0 for b in recent[1:] if b.c > 0]
    avg_rng_pct = sum(ranges) / len(ranges) if ranges else 0.0

    # Approximate variance drag on leveraged funds: 0.5 * (L - 1) / L * sigma_etf^2 per day
    # (for an inverse fund, effective drag vs underlying is ~ 0.5 * (L + 1) / L * sigma_etf^2)
    lev = max(1, int(leverage))
    drag_factor = (lev + 1) / (2 * lev) if side.upper() == "SHORT" else max(0, lev - 1) / (2 * lev)
    est_daily_decay_pct = drag_factor * var_daily * 100.0
    est_weekly_decay_pct = 5.0 * est_daily_decay_pct

    fc1, fc5 = _forecast_vols(bars) if use_forecast else (None, None)
    size_vol_pct, size_vol_source = daily_vol_pct, "20d_close"
    if fc1 is not None and fc1 > daily_vol_pct:
        size_vol_pct, size_vol_source = fc1, "forecast_1d"

    if size_vol_pct > 0:
        raw_sz = int(math.floor((target_daily_risk_pct / size_vol_pct) * 100.0))
        suggested = max(2, min(int(max_position_pct), raw_sz))
    else:
        suggested = int(max_position_pct)

    return {
        "ann_vol_pct": round(ann_vol_pct, 1),
        "daily_vol_pct": round(daily_vol_pct, 2),
        "avg_range_20d_pct": round(avg_rng_pct, 2),
        "est_weekly_decay_pct": round(est_weekly_decay_pct, 2),
        # Per-day drag and drag over the 3-day inverse time stop: decay compounds with holding time,
        # so a same-day hold pays about one day of it, not the weekly figure.
        "est_daily_decay_pct": round(est_daily_decay_pct, 2),
        "est_3d_decay_pct": round(3.0 * est_daily_decay_pct, 2),
        "suggested_max_pct": suggested,
        # Forecast daily vol for the next 1 / 5 trading days (None when not computed), and the vol the size used.
        "vol_fcst_1d_pct": round(fc1, 2) if fc1 is not None else None,
        "vol_fcst_5d_pct": round(fc5, 2) if fc5 is not None else None,
        "size_vol_pct": round(size_vol_pct, 2),
        "size_vol_source": size_vol_source,
    }


def alert_expectancy_pit(
    bars_by_symbol: dict[str, Sequence[Bar]],
    *,
    as_of_date: dt.date,
    horizon_days: int = 3,
    min_samples: int = 10,
) -> list[dict]:
    """Point-in-time forward return stats per K-line alert code. Strictly never uses bars > as_of_date."""
    buckets: dict[tuple[str, str], list[tuple[float, float]]] = {}
    for _sym, raw_bars in bars_by_symbol.items():
        bars = [b for b in raw_bars if b.d <= as_of_date]
        if len(bars) < kline.MIN_BARS + horizon_days:
            continue
        for i in range(kline.MIN_BARS - 1, len(bars) - horizon_days):
            a = kline.analyze(bars[: i + 1])
            if not a or not a["alerts"]:
                continue
            c0 = float(bars[i].c)
            if c0 <= 0:
                continue
            r1 = (float(bars[i + 1].c) / c0 - 1.0) * 100.0
            rh = (float(bars[i + horizon_days].c) / c0 - 1.0) * 100.0
            for al in a["alerts"]:
                key = (str(al["code"]), str(al["bias"]))
                buckets.setdefault(key, []).append((r1, rh))

    summary: list[dict] = []
    for (code, bias), rows in buckets.items():
        n = len(rows)
        if n < min_samples:
            continue
        avg_1d = sum(r[0] for r in rows) / n
        avg_hd = sum(r[1] for r in rows) / n
        win_rate = sum(1 for r in rows if r[1] > 0) / n * 100.0
        summary.append(
            {
                "code": code,
                "bias": bias,
                "samples": n,
                "horizon_days": horizon_days,
                "avg_1d_pct": round(avg_1d, 2),
                "avg_horizon_pct": round(avg_hd, 2),
                "win_rate_pct": round(win_rate, 1),
            }
        )
    summary.sort(key=lambda x: x["avg_horizon_pct"], reverse=True)
    return summary


def _copy_diag(payload: dict, *, cache_source: str) -> dict:
    clean = release_guard.scrub(payload)
    return {
        **clean,
        "etfs": [
            dict(x)
            for x in (clean.get("etfs") or [])
            if not release_guard.is_excluded(x.get("symbol"))
        ],
        "signal_expectancy_3d": [dict(x) for x in (clean.get("signal_expectancy_3d") or [])],
        "cache": cache_source,
    }


def _cache_key(market_data: MarketDataService, cfg: dict, as_of_date: dt.date) -> str:
    prof_cfg = cfg.get("profitability", {})
    max_pct = int(cfg.get("llm", {}).get("max_position_pct", 25))
    target_risk = float(prof_cfg.get("target_daily_risk_pct", 0.75))
    etfs = cfg.get("etfs") or []
    fp: list[list] = []
    if market_data.daily_bars_override is None:
        for e in etfs:
            p = settings.PRICES / f"{e.symbol}.json"
            if p.exists():
                st = p.stat()
                fp.append([e.symbol, e.leverage, e.side, st.st_mtime_ns, st.st_size])
            else:
                fp.append([e.symbol, e.leverage, e.side, 0, 0])
    else:
        for e in etfs:
            bars = market_data.get_daily_bars(e.symbol, as_of_date=as_of_date)
            if bars:
                fp.append([e.symbol, e.leverage, e.side, len(bars), bars[0].d.isoformat(), bars[-1].d.isoformat(), str(bars[-1].c)])
            else:
                fp.append([e.symbol, e.leverage, e.side, 0])
    raw = json.dumps(
        {
            "v": 2,
            "as_of_date": as_of_date.isoformat(),
            "max_pct": max_pct,
            "target_risk": target_risk,
            "fp": fp,
        },
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _load_disk_entry(path: Path, key: str) -> dict | None:
    try:
        if not path.exists():
            return None
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if isinstance(entries, dict) and isinstance(entries.get(key), dict):
            return release_guard.scrub(entries[key])
    except Exception:
        return None
    return None


def _save_disk_entry(path: Path, key: str, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, dict] = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("entries"), dict):
                    existing = dict(raw["entries"])
            except Exception:
                existing = {}
        existing.pop(key, None)
        existing[key] = {k: v for k, v in payload.items() if k != "cache"}
        while len(existing) > _MAX_DISK_ENTRIES:
            oldest = next(iter(existing))
            existing.pop(oldest, None)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps({"version": 1, "entries": existing}, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except Exception:
        pass


def universe_diagnostics(
    market_data: MarketDataService,
    cfg: dict,
    *,
    as_of_date: dt.date,
    cache_path: Path | None = None,
) -> dict:
    """Build point-in-time volatility sizing & historical alert expectancy with in-memory + disk caching."""
    key = _cache_key(market_data, cfg, as_of_date)
    with _CACHE_LOCK:
        if key in _MEM_CACHE:
            return _copy_diag(_MEM_CACHE[key], cache_source="memory")

    disk_target = (
        cache_path
        if cache_path is not None
        else (settings.DATA / "signal_stats_cache.json" if market_data.daily_bars_override is None else None)
    )
    if disk_target is not None:
        with _CACHE_LOCK:
            disk_hit = _load_disk_entry(disk_target, key)
            if disk_hit is not None:
                _MEM_CACHE[key] = disk_hit
                while len(_MEM_CACHE) > _MAX_MEM_ENTRIES:
                    _MEM_CACHE.pop(next(iter(_MEM_CACHE)), None)
                return _copy_diag(disk_hit, cache_source="disk")

    prof_cfg = cfg.get("profitability", {})
    max_pct = int(cfg.get("llm", {}).get("max_position_pct", 25))
    target_risk = float(prof_cfg.get("target_daily_risk_pct", 0.75))

    bars_by_sym: dict[str, list[Bar]] = {}
    etf_profiles: list[dict] = []
    for e in cfg.get("etfs") or []:
        if release_guard.is_excluded(e.symbol):
            continue
        bars = market_data.get_daily_bars(e.symbol, as_of_date=as_of_date)
        bars_by_sym[e.symbol] = bars
        vp = symbol_vol_profile(
            bars,
            e.leverage,
            e.side,
            max_position_pct=max_pct,
            target_daily_risk_pct=target_risk,
            use_forecast=forecast_allowed(e.theme),
        )
        a = kline.analyze(bars)
        etf_profiles.append(
            {
                "symbol": e.symbol,
                "theme": e.theme,
                "leverage": e.leverage,
                "side": e.side,
                "close": str(bars[-1].c) if bars else None,
                "asof": bars[-1].d.isoformat() if bars else None,
                "active_alerts": [al["code"] for al in (a["alerts"] if a else [])],
                **vp,
            }
        )

    signal_stats = alert_expectancy_pit(bars_by_sym, as_of_date=as_of_date, horizon_days=3)
    computed = {
        "as_of_date": as_of_date.isoformat(),
        "target_daily_risk_pct": target_risk,
        "etfs": etf_profiles,
        "signal_expectancy_3d": signal_stats,
    }
    with _CACHE_LOCK:
        _MEM_CACHE[key] = computed
        while len(_MEM_CACHE) > _MAX_MEM_ENTRIES:
            _MEM_CACHE.pop(next(iter(_MEM_CACHE)), None)
        if disk_target is not None:
            _save_disk_entry(disk_target, key, computed)
    return _copy_diag(computed, cache_source="computed")
