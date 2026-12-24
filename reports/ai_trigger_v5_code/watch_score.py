"""Score K-line watches on stored 5m bars (read-only). Same rules for every watch set, only closed bars:
trigger = the desk's own watches.evaluate_watch, on the first bar that closes after the watch was set and before
it expires;
entry = open of the next 5m bar; exit = last close of that day, or of the next trading day.
Excess = return minus the average return of all funds over the same minutes. Before costs."""

import bisect
import datetime as dt
import sqlite3
import statistics as st
from collections import defaultdict

from event_desk import calendar, settings, watches

STEP = {"5m": dt.timedelta(minutes=5), "1h": dt.timedelta(hours=1)}


def load(db):
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    best = {}
    for s, tf, b, o, h, lo, cl, v, src in c.execute(
        "select symbol,timeframe,bar_utc,open,high,low,close,volume,source from mtf_bars"
        " where timeframe in ('5m','1h')"
    ):
        t = dt.datetime.fromisoformat(b)
        day = t.astimezone(settings.NY).date()
        if not calendar.is_trading_day(day):
            continue
        opened, end = calendar.session_bounds_utc(day)
        if not opened <= t < end:
            continue
        k = (s, tf, t)
        if k not in best or src == "ibkr_paper":
            best[k] = dict(bar_utc=b, open=o, high=h, low=lo, close=cl, volume=v, source=src)
    c.close()
    out = defaultdict(list)
    for (s, tf, t), bar in sorted(best.items(), key=lambda x: x[0]):
        out[s, tf].append((t, bar))
    return out


def trigger(w, bars):
    """End time of the first closed bar that fires the watch, or None."""
    tf = w["timeframe"]
    if tf not in STEP:
        return None
    seq = bars.get((w["symbol"], tf), [])
    a, z = (dt.datetime.fromisoformat(w[k]) for k in ("created_utc", "expires_utc"))
    for i in range(bisect.bisect_left(seq, a - STEP[tf], key=lambda x: x[0]), len(seq)):
        end = seq[i][0] + STEP[tf]
        if end <= a:
            continue
        if end > z:
            return None
        if watches.evaluate_watch(w, [b for _, b in seq[max(0, i - 79) : i + 1]])["triggered"]:
            return end
    return None


def ret(sym, t, bars, nxt):
    seq = bars.get((sym, "5m"), [])
    i = bisect.bisect_left(seq, t, key=lambda x: x[0])
    if i >= len(seq) or seq[i][0] - t > dt.timedelta(minutes=15):
        return None
    day = t.astimezone(settings.NY).date()
    if nxt:
        day += dt.timedelta(days=1)
        while not calendar.is_trading_day(day):
            day += dt.timedelta(days=1)
    close = calendar.session_bounds_utc(day)[1]
    j = bisect.bisect_left(seq, close, key=lambda x: x[0]) - 1
    if j < i or close - seq[j][0] > dt.timedelta(minutes=30):
        return None
    return (float(seq[j][1]["close"]) / float(seq[i][1]["open"]) - 1) * 100


def score(ws, bars, label):
    funds = sorted({s for s, _ in bars})
    rows = []
    for w in ws:
        t = trigger(w, bars)
        r = dict(
            sym=w["symbol"], set=w["created_utc"][:16], cond=w["condition"], trig=t and t.isoformat()[:16]
        )
        for k, nxt in (("day", False), ("next", True)):
            x = ret(w["symbol"], t, bars, nxt) if t else None
            every = [y for f in funds if t and (y := ret(f, t, bars, nxt)) is not None]
            r[k] = x
            r[k + "_ex"] = x - st.mean(every) if x is not None and len(every) >= 10 else None
        rows.append(r)
    trig = [r for r in rows if r["trig"]]
    print(f"## {label}: {len(rows)} watches, {len(trig)} triggered")
    for k in ("day", "day_ex", "next", "next_ex"):
        by = defaultdict(list)
        for r in trig:
            if r[k] is not None:
                by[r["trig"][:10]].append(r[k])
        v = [x for d in by.values() for x in d]
        if len(v) < 2 or len(by) < 2:
            print("  ", k, v)
            continue
        m, n_days = st.mean(v), len(by)
        # standard error clustered by day: watches on one day move together
        se = (n_days / (n_days - 1) * sum(sum(x - m for x in d) ** 2 for d in by.values())) ** 0.5 / len(v)
        print(
            f"   {k:8} n={len(v):2} days={n_days} mean={m:+.2f}% se={se:.2f} median={st.median(v):+.2f}% up={sum(x > 0 for x in v)}/{len(v)}"
        )
    return rows
