"""Leveraged / inverse ETF end-of-day rebalance flow estimate (ETF specialist view).

A fund with signed leverage L and start-of-day AUM A must, after the underlying returns r since the
prior close, trade  A * (L^2 - L) * r  in the underlying (positive = BUY underlying). Derivation:
exposure after the move is L*A*(1+r); the target is L*A*(1+L*r) (the fund NAV moves by L*r).
Multiplier L^2 - L: +3 -> 6, +2 -> 2, -2 -> 6, -3 -> 12, +1 -> 0. Bull and inverse funds push the same way.

This is an ESTIMATE: r is derived from the ETF's own move, AUM comes from an override, a cached Massive
reference lookup (field availability for ETFs unverified) or is missing. Fails soft everywhere.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from pathlib import Path

from event_desk import calendar, release_guard, settings

CLOSE_HOUR = 16
MAX_FETCH_DEFAULT = 4  # Massive free plan: 5 requests/minute; never burst past this per call
ASSUMPTIONS = "estimate: r=(ETF move)/L; AUM=override or shares x prior close; full-day rebalance at the close; no half-day or flow netting"


def multiplier(leverage: int | float) -> float:
    return float(leverage * leverage - leverage)


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) != float("inf") else None


def _round(x: float | None, n: int = 2):
    return None if x is None else round(x, n)


def minutes_to_close(now_utc: dt.datetime) -> int | None:
    """Minutes until today's XNYS regular close (holidays and early closes included); None when the session is over or
    there is no session that day."""
    ny_date = now_utc.astimezone(settings.NY).date()
    try:
        if not calendar.is_trading_day(ny_date):
            return None
        _, close_utc = calendar.session_bounds_utc(ny_date)
    except Exception:  # noqa: BLE001 - calendar unavailable: no estimate of time left
        return None
    mins = (close_utc - now_utc.astimezone(dt.timezone.utc)).total_seconds() / 60
    return int(mins) if mins >= 0 else None


def _price(q) -> float | None:
    """Mid, else last, from a Quote object or a dict."""
    if q is None:
        return None
    if isinstance(q, dict):
        for k in ("mid", "last", "price"):
            v = _f(q.get(k))
            if v and v > 0:
                return v
        b, a = _f(q.get("bid")), _f(q.get("ask"))
        return (b + a) / 2 if b and a and b > 0 and a >= b else None
    mid = getattr(q, "mid", None)
    v = _f(mid() if callable(mid) else mid)
    if v and v > 0:
        return v
    v = _f(getattr(q, "last", None))
    return v if v and v > 0 else None


def prior_close(bars, today: dt.date) -> float | None:
    """Close of the latest bar dated strictly before `today` (bars: objects with .d/.c or (date, close))."""
    best = None
    for b in bars or []:
        d, c = (b.d, b.c) if hasattr(b, "d") else (b[0], b[1])
        if d < today and (best is None or d > best[0]):
            best = (d, c)
    v = _f(best[1]) if best else None
    return v if v and v > 0 else None


# ---------------------------------------------------------------- AUM providers


def _cache_file(cache_dir: Path | None, now_utc: dt.datetime) -> Path:
    return (cache_dir or settings.DATA) / f"rebalance_aum_{now_utc.astimezone(settings.NY).date().isoformat()}.json"


def _read_cache(p: Path) -> dict:
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        return doc if isinstance(doc, dict) and isinstance(doc.get("entries"), dict) else {"entries": {}}
    except (OSError, ValueError):
        return {"entries": {}}


def make_massive_fetcher(client) -> Callable[[str], dict | None]:
    """Fetcher over the desk's data.Massive client: GET /v3/reference/tickers/{ticker} -> `results` dict."""

    def fetch(symbol: str):
        body = client.get(f"rebalance_ref_{symbol}", f"/v3/reference/tickers/{symbol}")
        res = body.get("results")
        return res if isinstance(res, dict) else None

    return fetch


def _shares_from(results: dict | None) -> tuple[float | None, str]:
    """Shares outstanding from a ticker-details `results` dict; field names per Massive docs."""
    if not results:
        return None, "empty reference response"
    for k in ("share_class_shares_outstanding", "weighted_shares_outstanding"):
        v = _f(results.get(k))
        if v and v > 0:
            return v, k
    return None, "no shares-outstanding field in reference response"


def resolve_aum(
    symbols: list[str],
    prior_closes: dict[str, float | None],
    now_utc: dt.datetime,
    override: dict | None = None,
    fetcher: Callable[[str], dict | None] | None = None,
    cache_dir: Path | None = None,
    max_fetch: int = MAX_FETCH_DEFAULT,
) -> dict[str, dict]:
    """{symbol: {"aum_usd": float|None, "source": str, "reason": str}}. Chain: override -> per-day cache/fetch -> missing.

    The fetcher is never called unless injected. At most `max_fetch` fetches per call (rest marked missing,
    not cached, so a later call can fill them); a RateLimited/other error stops further fetching.
    """
    override = {str(k).upper(): v for k, v in (override or {}).items()}
    out: dict[str, dict] = {}
    cache_p = _cache_file(cache_dir, now_utc)
    cache = _read_cache(cache_p)
    entries = cache["entries"]
    dirty, fetched, stop = False, 0, ""
    for s in symbols:
        o = _f(override.get(s))
        if o and o > 0:
            out[s] = {"aum_usd": o, "source": "override", "reason": ""}
            continue
        pc = prior_closes.get(s)
        ent = entries.get(s)
        if ent is None and fetcher is not None and not stop:
            if fetched >= max_fetch:
                stop = "fetch budget exhausted (rate limit)"
            else:
                fetched += 1
                try:
                    release_guard.assert_allowed(s, context="rebalance_flow.aum")
                    shares, src = _shares_from(fetcher(s))
                    ent = {"shares": shares, "field": src if shares else "", "reason": "" if shares else src}
                    entries[s] = ent
                    dirty = True
                except Exception as exc:  # noqa: BLE001 - fail soft; includes RateLimited / DataError
                    stop = f"fetch failed: {type(exc).__name__}"
        if ent and ent.get("shares") and pc:
            out[s] = {"aum_usd": ent["shares"] * pc, "source": f"massive:{ent.get('field')}*prior_close", "reason": ""}
        else:
            why = (ent or {}).get("reason") or stop or ("no override, no fetcher" if fetcher is None else "unavailable")
            if ent and ent.get("shares") and not pc:
                why = "no prior close"
            out[s] = {"aum_usd": None, "source": "", "reason": why}
    if dirty:
        cache["fetched_utc"] = now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
        try:
            cache_p.parent.mkdir(parents=True, exist_ok=True)
            cache_p.write_text(json.dumps(cache), encoding="utf-8")
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- fund list


def funds_for(
    theme_or_symbol: str,
    etfs,
    quotes: dict,
    daily_bars: dict,
    now_utc: dt.datetime,
    aum_info: dict[str, dict] | None = None,
) -> list[dict]:
    """Fund dicts for a theme (all its ETFs) or a single ETF symbol, from the universe `settings.load()["etfs"]`.

    quotes: {symbol: Quote | dict}; daily_bars: {symbol: bars}; aum_info: output of resolve_aum (optional).
    Underlying return approximation: r = (price / prior_close - 1) / L.
    """
    key = str(theme_or_symbol or "").strip()
    sel = [e for e in etfs if e.symbol.upper() == key.upper()] or [e for e in etfs if e.theme.lower() == key.lower()]
    today = now_utc.astimezone(settings.NY).date()
    funds = []
    for e in sel:
        px, pc = _price(quotes.get(e.symbol)), prior_close(daily_bars.get(e.symbol), today)
        signed = abs(e.leverage) * settings.side_sign(e.side)  # desk.toml sides are LONG / SHORT
        r = (px / pc - 1) / signed if px and pc else None
        info = (aum_info or {}).get(e.symbol) or {}
        funds.append(
            {
                "symbol": e.symbol,
                "theme": e.theme,
                "leverage": signed,
                "aum_usd": info.get("aum_usd"),
                "underlying_return": r,
                "aum_note": info.get("reason", ""),
            }
        )
    return funds


# ---------------------------------------------------------------- estimate


def estimate_flows(funds: list[dict], now_utc: dt.datetime) -> dict:
    mtc = minutes_to_close(now_utc)
    themes: dict[str, dict] = {}
    for f in funds:
        t = themes.setdefault(f.get("theme") or "?", {"funds": [], "missing": [], "_aum": 0.0, "_flow": 0.0, "_n": 0})
        L, A, r = _f(f.get("leverage")), _f(f.get("aum_usd")), _f(f.get("underlying_return"))
        sym = f["symbol"]
        row = {"symbol": sym, "leverage": L, "multiplier": _round(multiplier(L)) if L is not None else None}
        if L is None or r is None:
            t["missing"].append(f"{sym}: no price/prior close")
            row["flow_usd_m"] = None
        elif multiplier(L) == 0:
            row["flow_usd_m"] = 0.0  # 1x: no rebalance, whether or not AUM is known
            if A:
                t["_aum"] += A
        elif A is None or A <= 0:
            t["missing"].append(f"{sym}: no AUM" + (f" ({f['aum_note']})" if f.get("aum_note") else ""))
            row["flow_usd_m"] = None
        else:
            flow = A * multiplier(L) * r
            row["flow_usd_m"] = _round(flow / 1e6, 1)
            row["aum_usd_m"] = _round(A / 1e6, 1)
            t["_flow"] += flow
            t["_aum"] += A
            t["_n"] += 1
        t["funds"].append(row)
    out_themes = {}
    for name, t in themes.items():
        flow, aum = t["_flow"], t["_aum"]
        direction = "BUY" if flow > 0 else "SELL" if flow < 0 else "NONE"
        pct = flow / aum * 100 if aum > 0 and t["_n"] else None
        if t["_n"] == 0:
            interp = "no flow estimate (AUM or price missing)"
        else:
            interp = f"leveraged funds must {direction} ~${abs(flow) / 1e6:.0f}M of the underlying into the close" + (
                f" ({abs(pct):.1f}% of fund AUM)" if pct is not None else ""
            )
            if mtc is None:
                interp += "; cash session not open, flow is for the next close"
        out_themes[name] = {
            "funds": t["funds"],
            "total_flow_usd_m": _round(flow / 1e6, 1) if t["_n"] else None,
            "direction": direction if t["_n"] else None,
            "flow_pct_of_theme_aum": _round(pct),
            "funds_missing": t["missing"],
            "interpretation": interp,
        }
    return {
        "available": bool(out_themes) and any(v["direction"] for v in out_themes.values()),
        "estimate": True,
        "minutes_to_close": mtc,
        "assumptions": ASSUMPTIONS,
        "themes": out_themes,
        **({} if out_themes else {"reason": "no funds"}),
    }


def summarize(result: dict) -> str:
    if not result.get("themes"):
        return "rebalance flow: n/a (" + str(result.get("reason", "no data")) + ")"
    parts = []
    for name, t in result["themes"].items():
        if t["direction"] is None:
            parts.append(f"{name} n/a")
        else:
            miss = f" ({len(t['funds_missing'])} missing)" if t["funds_missing"] else ""
            parts.append(f"{name} {t['direction']} ${abs(t['total_flow_usd_m']):.0f}M{miss}")
    mtc = result.get("minutes_to_close")
    s = "EOD rebalance est: " + "; ".join(parts) + (f"; {mtc}m to close" if mtc is not None else "")
    return s if len(s) <= 200 else s[:197] + "..."
