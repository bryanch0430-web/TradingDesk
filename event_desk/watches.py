"""AI-configured K-line / candle-change watches (`set_kline_watch`) and Decimal evaluators."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation

from event_desk import mtf, release_guard

VALID_TIMEFRAMES = frozenset({"5m", "1h", "1d"})
VALID_CONDITIONS = frozenset(
    {
        "CLOSE_ABOVE",
        "CLOSE_BELOW",
        "BREAK_HIGH",
        "BREAK_LOW",
        "RECLAIM_VWAP",
        "RECLAIM_SMA20",
        "SQUEEZE_BREAKOUT",
        "PCT_MOVE",
    }
)
PRICE_REQUIRED_CONDITIONS = frozenset({"CLOSE_ABOVE", "CLOSE_BELOW", "BREAK_HIGH", "BREAK_LOW"})
DEFAULT_MAX_ACTIVE_WATCHES = 12  # only when desk.toml has no readable [watches].max_active
MAX_ACTIVE_WATCHES_CEILING = 50  # worker.scan_kline_watches_once lists at most 50 active watches
MAX_TTL_HOURS = 48


def max_active_watches(cfg: dict | None) -> int:
    """How many ACTIVE K-line watches the AI may hold: desk.toml [watches].max_active, clamped to 1..50."""
    raw = ((cfg or {}).get("watches") or {}).get("max_active", DEFAULT_MAX_ACTIVE_WATCHES)
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_ACTIVE_WATCHES
    return max(1, min(MAX_ACTIVE_WATCHES_CEILING, n))

_D0 = Decimal("0")
_D1 = Decimal("1")
_D100 = Decimal("100")


def _parse_dec(raw: object, *, field: str, allow_none: bool = False) -> Decimal | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if allow_none:
            return None
        raise ValueError(f"{field} is required")
    if isinstance(raw, bool):
        raise ValueError(f"{field} must be numeric")
    try:
        d = Decimal(str(raw).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid {field}: {raw!r}") from exc
    if not d.is_finite():
        raise ValueError(f"non-finite {field}: {raw!r}")
    return d


def validate_watch_spec(
    *,
    symbol: str,
    timeframe: str = "5m",
    condition: str,
    target_price: object = None,
    target_pct: object = None,
    min_vol_ratio: object = "0",
    ttl_hours: object = 6,
    note: str = "",
    universe: set[str] | None = None,
) -> dict:
    """Validate and normalize an AI K-line watch specification using Decimal math."""
    sym = release_guard.assert_allowed(symbol, context="watches.validate_watch_spec")
    if universe is not None and sym not in universe:
        raise ValueError(f"unknown symbol {sym!r}")

    tf = str(timeframe or "5m").strip().lower()
    if tf not in VALID_TIMEFRAMES:
        raise ValueError(f"unsupported timeframe {tf!r}; expected one of {sorted(VALID_TIMEFRAMES)}")

    cond = str(condition or "").strip().upper()
    if cond not in VALID_CONDITIONS:
        raise ValueError(f"unsupported condition {cond!r}; expected one of {sorted(VALID_CONDITIONS)}")

    px = _parse_dec(target_price, field="target_price", allow_none=cond not in PRICE_REQUIRED_CONDITIONS)
    if px is not None and px <= _D0:
        raise ValueError("target_price must be > 0")

    pct_d = _parse_dec(target_pct, field="target_pct", allow_none=cond != "PCT_MOVE")
    if cond == "PCT_MOVE" and (pct_d is None or pct_d == _D0):
        raise ValueError("target_pct must be non-zero for PCT_MOVE")

    vol_d = _parse_dec(min_vol_ratio if min_vol_ratio is not None else "0", field="min_vol_ratio", allow_none=False)
    assert vol_d is not None
    if vol_d < _D0:
        raise ValueError("min_vol_ratio must be >= 0")

    try:
        ttl = int(ttl_hours if ttl_hours is not None else 6)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid ttl_hours: {ttl_hours!r}") from exc
    ttl = max(1, min(MAX_TTL_HOURS, ttl))

    return {
        "symbol": sym,
        "timeframe": tf,
        "condition": cond,
        "target_price": str(px) if px is not None else None,
        "target_pct": str(pct_d) if pct_d is not None else None,
        "min_vol_ratio": str(vol_d),
        "ttl_hours": ttl,
        "note": str(note or "").strip()[:240],
    }


def _to_bar_dicts(bars: Sequence[object]) -> list[dict]:
    if not bars:
        return []
    first = bars[0]
    if isinstance(first, dict):
        return list(bars)  # type: ignore[arg-type]
    return mtf.daily_to_dicts(bars)  # type: ignore[arg-type]


def _bar_time(bar: dict) -> str:
    return str(bar.get("bar_utc") or bar.get("date") or bar.get("time") or "")


def evaluate_watch(watch: dict, bars: Sequence[object]) -> dict:
    """Evaluate a watch against ordered historical bars up to as_of (strictly Decimal)."""
    norm = _to_bar_dicts(bars)
    if len(norm) < 2:
        return {"triggered": False, "trigger_price": None, "bar_utc": None, "detail": "K 棒數量不足"}

    cond = str(watch.get("condition") or "").upper()
    tf = str(watch.get("timeframe") or "5m").lower()
    last = norm[-1]
    prev = norm[-2]
    close_d = Decimal(str(last["close"]))
    open_d = Decimal(str(last["open"]))
    high_d = Decimal(str(last["high"]))
    low_d = Decimal(str(last["low"]))
    prev_close = Decimal(str(prev["close"]))
    bar_t = _bar_time(last)

    min_vol = Decimal(str(watch.get("min_vol_ratio") or "0"))
    hist_vols = [max(_D0, Decimal(str(b.get("volume") or "0"))) for b in norm[-21:-1]]
    avg_vol = sum(hist_vols, _D0) / Decimal(len(hist_vols)) if hist_vols else _D0
    last_vol = max(_D0, Decimal(str(last.get("volume") or "0")))
    vol_ratio = (last_vol / avg_vol).quantize(Decimal("0.01")) if avg_vol > _D0 else None
    if min_vol > _D0 and vol_ratio is not None and vol_ratio < min_vol:
        return {
            "triggered": False,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"量比 {vol_ratio}x < 門檻 {min_vol}x",
        }

    vol_note = f"（量比 {vol_ratio}x）" if vol_ratio is not None else ""

    if cond == "CLOSE_ABOVE":
        tgt = Decimal(str(watch["target_price"]))
        hit = close_d >= tgt
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 收盤 {close_d} >= 目標 {tgt}{vol_note}" if hit else f"{tf} 收盤 {close_d} < {tgt}",
        }

    if cond == "CLOSE_BELOW":
        tgt = Decimal(str(watch["target_price"]))
        hit = close_d <= tgt
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 收盤 {close_d} <= 目標 {tgt}{vol_note}" if hit else f"{tf} 收盤 {close_d} > {tgt}",
        }

    if cond == "BREAK_HIGH":
        tgt = Decimal(str(watch["target_price"]))
        hit = high_d >= tgt
        px = max(close_d, tgt)
        return {
            "triggered": hit,
            "trigger_price": str(px),
            "bar_utc": bar_t,
            "detail": f"{tf} 高點 {high_d} 突破 {tgt}{vol_note}" if hit else f"{tf} 高點 {high_d} < {tgt}",
        }

    if cond == "BREAK_LOW":
        tgt = Decimal(str(watch["target_price"]))
        hit = low_d <= tgt
        px = min(close_d, tgt)
        return {
            "triggered": hit,
            "trigger_price": str(px),
            "bar_utc": bar_t,
            "detail": f"{tf} 低點 {low_d} 跌破 {tgt}{vol_note}" if hit else f"{tf} 低點 {low_d} > {tgt}",
        }

    if cond == "PCT_MOVE":
        tgt_pct = Decimal(str(watch["target_pct"]))
        if prev_close <= _D0:
            return {"triggered": False, "trigger_price": None, "bar_utc": bar_t, "detail": "前收無效"}
        chg = ((close_d / prev_close) - _D1) * _D100
        chg_q = chg.quantize(Decimal("0.01"))
        hit = chg >= tgt_pct if tgt_pct > _D0 else chg <= tgt_pct
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 單棒漲跌 {chg_q:+}% 觸及 {tgt_pct:+}%{vol_note}",
        }

    if cond == "RECLAIM_SMA20":
        closes = [Decimal(str(b["close"])) for b in norm]
        smas = mtf.sma_series(closes, 20)
        cur_raw, prev_raw = smas[-1], smas[-2]
        if cur_raw is None:
            return {"triggered": False, "trigger_price": None, "bar_utc": bar_t, "detail": "20MA 資料不足"}
        cur_sma = Decimal(str(cur_raw))
        prev_sma = Decimal(str(prev_raw)) if prev_raw is not None else cur_sma
        crossed = prev_close <= prev_sma or low_d <= cur_sma
        hit = close_d > cur_sma and close_d >= open_d and crossed
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 收盤 {close_d} 站回 20MA ({cur_sma.quantize(Decimal('0.01'))}){vol_note}",
        }

    if cond == "RECLAIM_VWAP":
        if tf == "1d":
            return {"triggered": False, "trigger_price": None, "bar_utc": bar_t, "detail": "VWAP 僅適用於盤中 K 棒"}
        vws = mtf.vwap_series(norm)
        cur_vw_raw, prev_vw_raw = vws[-1], vws[-2]
        if cur_vw_raw is None:
            return {"triggered": False, "trigger_price": None, "bar_utc": bar_t, "detail": "VWAP 不可用"}
        cur_vw = Decimal(str(cur_vw_raw))
        prev_vw = Decimal(str(prev_vw_raw)) if prev_vw_raw is not None else cur_vw
        crossed = prev_close <= prev_vw or low_d <= cur_vw
        hit = close_d > cur_vw and close_d >= open_d and crossed
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 收盤 {close_d} 站回 VWAP ({cur_vw.quantize(Decimal('0.01'))}){vol_note}",
        }

    if cond == "SQUEEZE_BREAKOUT":
        info = mtf.analyze_timeframe(norm, tf, ma_window=20)
        hit = bool(info.get("available") and info.get("squeeze_breakout"))
        return {
            "triggered": hit,
            "trigger_price": str(close_d),
            "bar_utc": bar_t,
            "detail": f"{tf} 波動壓縮向上突破 {close_d}{vol_note}" if hit else f"{tf} 尚未波動壓縮突破",
        }

    raise ValueError(f"unsupported condition {cond!r}")


def describe_watch(w: dict) -> str:
    cond = w.get("condition", "")
    sym = w.get("symbol", "")
    tf = w.get("timeframe", "")
    if w.get("target_price") is not None:
        tgt = w["target_price"]
    elif w.get("target_pct") is not None:
        tgt = f"{w['target_pct']}%"
    else:
        tgt = ""
    return f"{sym} [{tf}] {cond}{f' {tgt}' if tgt else ''}"


def build_watch_headline(w: dict, eval_res: dict) -> str:
    note = str(w.get("note") or "").strip()
    base = f"[K線追蹤觸發 {describe_watch(w)}] {eval_res.get('detail') or ''}"
    return f"{base} — {note}" if note else base


def utc_expiry(now_utc: dt.datetime, ttl_hours: int) -> dt.datetime:
    return now_utc.astimezone(dt.timezone.utc) + dt.timedelta(hours=max(1, min(MAX_TTL_HOURS, int(ttl_hours))))
