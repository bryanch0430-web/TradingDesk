"""What did the price do after each setup/watch event? Read-only.
Entry = first 5m bar opening at or after the event. Run from the main checkout."""

import collections
import datetime as d
import glob
import json
import sqlite3
import statistics as st
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def p(x):
    return d.datetime.fromisoformat(x)


bars = collections.defaultdict(dict)
ev = {}
for f in ["data/desk/desk.db"] + [
    g.replace("\\", "/") for g in glob.glob("data/desk/archive/**/*.db", recursive=True)
]:
    c = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=20)
    for q in (
        "select symbol,bar_utc,open,close from mtf_bars where timeframe='5m'",
        "select symbol,bar_utc,open,close from intraday_bars",
    ):
        try:
            for s, b, o, cl in c.execute(q):
                bars[s][p(b)] = (float(o), float(cl))
        except Exception as x:
            print(f, x)
    for i, t, s, r, pl in c.execute(
        "select event_id,event_type,symbols_json,created_utc,payload_json from events"
        " where event_type in ('MTF_SETUP','KLINE_WATCH')"
    ):
        ev[i] = (t, json.loads(s)[0], p(r), json.loads(pl or "{}"))
print({s: len(b) for s, b in list(bars.items())[:3]}, "events", len(ev))
seen = set()
out = []
miss = 0
for _, (t, s, r, pl) in sorted(ev.items(), key=lambda x: x[1][2]):
    day = r.astimezone(NY).date()
    b = pl.get("bar_utc")
    if b and p(b).astimezone(NY).date() != day:
        continue  # yesterday's bar: fault fixed in iteration 6
    if (s, day) in seen:
        continue  # first signal per fund and day only
    ks = sorted(
        k
        for k in bars[s]
        if k.astimezone(NY).date() == day
        and k >= r
        and d.time(9, 30) <= k.astimezone(NY).time() < d.time(16)
    )
    full = [k for k in ks if k.astimezone(NY).time() >= d.time(15, 50)]
    if len(ks) < 3 or not full:
        miss += 1
        continue
    seen.add((s, day))
    e = bars[s][ks[0]][0]
    out.append(
        (t, s, day, (bars[s][ks[-1]][1] / e - 1) * 100, (max(bars[s][k][1] for k in ks) / e - 1) * 100)
    )
print("usable first signals", len(out), "no complete bars", miss, "days", len({o[2] for o in out}))
for t in ("MTF_SETUP", "KLINE_WATCH", None):
    x = [o for o in out if t in (None, o[0])]
    if not x:
        continue
    r = [o[3] for o in x]
    m = [o[4] for o in x]
    print(
        t or "ALL",
        len(x),
        "to close mean %.2f median %.2f" % (st.mean(r), st.median(r)),
        "| best close later that day median %.2f" % st.median(m),
        "| close beats 0.63%%: %d, 2%%: %d" % (sum(v > 0.63 for v in r), sum(v > 2 for v in r)),
    )
by = collections.defaultdict(list)
for o in out:
    by[o[2]].append(o[3])
print({str(k): (len(v), round(st.mean(v), 2)) for k, v in by.items()})
