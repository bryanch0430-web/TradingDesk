"""Score one replay run: its watches (watch_score rules) and, exploratory, its direct BUYs (bought at the open of the
first 5m bar after the review). Usage: python score_replay.py <archive desk.db> <run dir> [<run dir> ...]"""
import glob
import json
import sqlite3
import statistics as st
import sys

import watch_score as w

from event_desk import settings

bars = w.load(sys.argv[1])
funds = sorted({s for s, _ in bars})
for run in sys.argv[2:]:
    watches, buys, reviews = [], [], 0
    for db in sorted(glob.glob(run + "/*.db")):
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        c.row_factory = sqlite3.Row
        watches += [dict(r) for r in c.execute("select * from kline_watches")]
        c.close()
    for f in sorted(glob.glob(run + "/*.jsonl")):
        for line in open(f, encoding="utf-8"):
            r = json.loads(line)
            reviews += "status" in r
            buys += [(r["when"], d["symbol"], d["size_pct"]) for d in r.get("decisions", []) if d["action"] == "BUY"]
    print(f"#### {run.split('/')[-1]}: {reviews} reviews, {len(buys)} direct BUYs")
    for r in w.score(watches, bars, "watches"):
        print("     ", r)
    ex = []
    for when, sym, size in buys:
        t = settings.parse_utc(when)
        line = [when[:16], sym, size]
        for nxt in (False, True):
            x, every = w.ret(sym, t, bars, nxt), [y for f in funds if (y := w.ret(f, t, bars, nxt)) is not None]
            line += [x is not None and round(x, 2), x is not None and round(x - st.mean(every), 2)]
        ex.append(line)
    print("   BUY: time, fund, AI size %, return to close, vs average fund, return to next close, vs average fund")
    for line in ex:
        print("     ", line)
    for i, name in ((3, "to close"), (5, "to next close")):
        v = [x[i] for x in ex if x[i] is not False]
        if len(v) > 1:
            print(f"   mean {name}: {st.mean(v):+.2f}% (n={len(v)}, up {sum(x > 0 for x in v)})")
