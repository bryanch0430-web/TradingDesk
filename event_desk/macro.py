"""Macro & volatility regime data provider.

Combines:
- yfinance benchmarks (^VIX, ^VIX3M term structure, ^TNX, ^IRX, ^FVX, DXY, WTI, Gold/Silver, HYG, TLT, TIP, sector ETFs)
- FRED real yield (DFII10) and 10Y breakeven inflation (T10YIE) via official FRED API or public CSV.

Used strictly as point-in-time market context for AI research and dashboard display.
NEVER used as intraday execution quotes for order placement.
"""

from __future__ import annotations

import datetime as dt
import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from event_desk import release_guard, settings

FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


def classify_vix_regime(vix: Decimal | float | None) -> tuple[str, str]:
    """Classify volatility regime and 3x ETF decay guidance from VIX level."""
    if vix is None:
        return "UNKNOWN", "尚無 VIX 數據，請依個別 ETF 波動度調整倉位。"
    v = float(vix)
    if v < 15.0:
        return "LOW_VOL", "低波動環境 (VIX < 15)：槓桿耗損較溫和，但須留意突發跳空反轉。"
    if v < 22.0:
        return "NORMAL", "常態波動環境 (15 <= VIX < 22)：適合依波動度動態調整倉位，嚴守 1–5 天持有期。"
    if v < 30.0:
        return "ELEVATED", "高波動環境 (22 <= VIX < 30)：3x ETF 複利耗損顯著加劇，建議縮減單筆倉位並縮短持有天數。"
    return "STRESS", "極端壓力環境 (VIX >= 30)：槓桿 ETF 雙向劇烈耗損風險極高，非極高確信度應偏向觀望或極小倉位。"


def classify_vix_term(vix: str | None, vix3m: str | None) -> tuple[str | None, str]:
    """Compute VIX / VIX3M term ratio and state (BACKWARDATION >= 1.0 signals acute panic)."""
    if vix is None or vix3m is None:
        return None, "UNKNOWN"
    try:
        v1 = Decimal(str(vix))
        v3 = Decimal(str(vix3m))
        if v3 <= 0:
            return None, "UNKNOWN"
        ratio = (v1 / v3).quantize(Decimal("0.001"))
        if ratio >= Decimal("1.00"):
            return str(ratio), "BACKWARDATION"
        if ratio >= Decimal("0.95"):
            return str(ratio), "FLAT"
        return str(ratio), "CONTANGO"
    except Exception:
        return None, "UNKNOWN"


def _default_yf_fetcher(symbols: list[str]) -> dict[str, dict]:
    checked = [release_guard.assert_allowed(s, context="macro._default_yf_fetcher") for s in symbols]
    import yfinance as yf

    out: dict[str, dict] = {}
    for sym in checked:
        try:
            hist = yf.Ticker(sym).history(period="5d", interval="1d", auto_adjust=False)
            if hist is None or hist.empty:
                continue
            closes = [float(x) for x in hist["Close"].dropna().tolist()]
            if not closes:
                continue
            last_c = Decimal(str(round(closes[-1], 4)))
            chg_pct = None
            if len(closes) >= 2 and closes[-2] > 0:
                chg_pct = str(Decimal(str(round((closes[-1] / closes[-2] - 1) * 100, 2))))
            out[sym] = {"close": str(last_c), "chg_1d_pct": chg_pct}
        except Exception:
            continue
    return out


def fetch_fred_series(
    series_ids: list[str],
    *,
    now_utc: dt.datetime | None = None,
    api_key: str | None = None,
    opener=urllib.request.urlopen,
) -> tuple[dict[str, dict], str]:
    """Fetch latest FRED observations using official API when FRED_API_KEY is set, else zero-key public CSV."""
    ts = now_utc or settings.utcnow()
    key = (api_key if api_key is not None else settings.fred_key()).strip()
    start_d = (ts.date() - dt.timedelta(days=90)).isoformat()
    out: dict[str, dict] = {}
    src = "fred_api" if key else "fred_public_csv"

    for sid in series_ids:
        try:
            if key:
                params = urllib.parse.urlencode(
                    {
                        "series_id": sid,
                        "api_key": key,
                        "file_type": "json",
                        "sort_order": "desc",
                        "limit": "5",
                    }
                )
                req = urllib.request.Request(f"{FRED_API_URL}?{params}", headers={"User-Agent": "DeskMacro/1.0"})
                with opener(req, timeout=12) as r:
                    body = json.loads(r.read(200_000).decode("utf-8"))
                for obs in body.get("observations") or []:
                    val = str(obs.get("value") or "").strip()
                    if val and val != ".":
                        out[sid] = {"value": str(Decimal(val)), "date": str(obs.get("date") or "")}
                        break
            else:
                url = f"{FRED_CSV_URL}?id={urllib.parse.quote(sid)}&cosd={start_d}"
                req = urllib.request.Request(url, headers={"User-Agent": "DeskMacro/1.0"})
                with opener(req, timeout=12) as r:
                    text = r.read(200_000).decode("utf-8", errors="replace")
                for line in reversed(text.splitlines()):
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) == 2 and parts[1] and parts[1] != "." and parts[0][:4].isdigit():
                        out[sid] = {"value": str(Decimal(parts[1])), "date": parts[0]}
                        break
        except Exception:
            continue
    return out, (src if out else "unavailable")


def fetch_macro_snapshot(
    cfg: dict,
    *,
    now_utc: dt.datetime | None = None,
    fetcher=None,
    fred_fetcher=None,
) -> dict:
    """Fetch macro indicators, VIX term structure, Gold/Silver ratio, and FRED real yields."""
    ts = now_utc or settings.utcnow()
    mcfg = cfg.get("macro", {})
    symbols = list(
        mcfg.get(
            "symbols",
            [
                "^VIX",
                "^VIX3M",
                "^TNX",
                "^IRX",
                "^FVX",
                "DX-Y.NYB",
                "CL=F",
                "GC=F",
                "SI=F",
                "HYG",
                "TLT",
                "TIP",
                "SPY",
                "SMH",
                "XLF",
                "XBI",
                "IWM",
                "XLE",
                "GLD",
                "SLV",
            ],
        )
    )
    for sym in symbols:
        release_guard.assert_allowed(sym, context="macro.fetch_macro_snapshot")
    fn = fetcher or _default_yf_fetcher
    quotes = release_guard.scrub(fn(symbols))

    fred_series_ids = list(mcfg.get("fred_series", ["DFII10", "T10YIE"]))
    fred_data: dict[str, dict] = {}
    fred_src = "disabled"
    if mcfg.get("fred_enabled", True):
        if fred_fetcher is not None:
            fred_data, fred_src = fred_fetcher(fred_series_ids, ts)
        elif fetcher is None:
            fred_data, fred_src = fetch_fred_series(fred_series_ids, now_utc=ts)

    vix_raw = (quotes.get("^VIX") or {}).get("close")
    vix3m_raw = (quotes.get("^VIX3M") or {}).get("close")
    vix_dec = Decimal(vix_raw) if vix_raw is not None else None
    regime, guidance = classify_vix_regime(vix_dec)
    term_ratio, term_state = classify_vix_term(vix_raw, vix3m_raw)

    gold_raw = (quotes.get("GC=F") or {}).get("close")
    silver_raw = (quotes.get("SI=F") or {}).get("close")
    gold_silver_ratio = None
    if gold_raw is not None and silver_raw is not None:
        try:
            g, s = Decimal(gold_raw), Decimal(silver_raw)
            if s > 0:
                gold_silver_ratio = str((g / s).quantize(Decimal("0.01")))
        except Exception:
            gold_silver_ratio = None

    real_10y = (fred_data.get("DFII10") or {}).get("value")
    be_10y = (fred_data.get("T10YIE") or {}).get("value")

    notes = [guidance]
    if term_state == "BACKWARDATION":
        notes.append(f"VIX/VIX3M={term_ratio} 處於逆價差 (BACKWARDATION)，短期恐慌急升，嚴防 3x ETF 雙向掃蕩。")
    if real_10y is not None:
        notes.append(f"FRED 10Y 實質利率 (DFII10)={real_10y}%，10Y 通膨預期={be_10y or '—'}%。")

    return {
        "taken_utc": ts.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        "source": "yfinance_macro" if quotes else "unavailable",
        "regime": regime,
        "guidance": " ".join(notes),
        "vix": vix_raw,
        "vix3m": vix3m_raw,
        "vix_term_ratio": term_ratio,
        "vix_term_state": term_state,
        "tnx_yield": (quotes.get("^TNX") or {}).get("close"),
        "irx_yield": (quotes.get("^IRX") or {}).get("close"),
        "fvx_yield": (quotes.get("^FVX") or {}).get("close"),
        "dxy": (quotes.get("DX-Y.NYB") or {}).get("close"),
        "wti_crude": (quotes.get("CL=F") or {}).get("close"),
        "gold_price": gold_raw,
        "silver_price": silver_raw,
        "gold_silver_ratio": gold_silver_ratio,
        "hyg_chg_1d": (quotes.get("HYG") or {}).get("chg_1d_pct"),
        "tlt_chg_1d": (quotes.get("TLT") or {}).get("chg_1d_pct"),
        "tip_chg_1d": (quotes.get("TIP") or {}).get("chg_1d_pct"),
        "real_yield_10y": real_10y,
        "breakeven_10y": be_10y,
        "fred_source": fred_src,
        "fred_series": fred_data,
        "benchmarks": quotes,
    }
