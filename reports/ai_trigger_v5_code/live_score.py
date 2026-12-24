"""Live scorecard of the v5 trigger, one block per New York day. Read-only; needs no broker and calls no AI.
Usage: python reports/ai_trigger_v5_code/live_score.py [--since YYYY-MM-DD] [desk.db]
Follows the chain: review -> watch set -> watch fired -> AI says BUY -> risk reviewer -> order -> fill, with fees."""

import argparse
import collections
import datetime as dt
import json
import sqlite3
import zoneinfo

NY = zoneinfo.ZoneInfo("America/New_York")
ap = argparse.ArgumentParser()
ap.add_argument("db", nargs="?", default="data/desk/desk.db")
ap.add_argument("--since", default="2026-12-24")
args = ap.parse_args()
con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=20)
con.row_factory = sqlite3.Row


def day(utc):
    return dt.datetime.fromisoformat(utc).astimezone(NY).date().isoformat()


days = collections.defaultdict(lambda: collections.defaultdict(list))
for r in con.execute("select * from research_runs where is_replay=0 and started_utc>=?", (args.since,)):
    d = days[day(r["started_utc"])]
    d["runs"].append(r["trigger_type"])
    d["failed"] += [r["trigger_type"]] if r["completed_utc"] and r["status"] != "OK" else []
    for x in json.loads(r["decisions_json"] or "[]") or []:
        rr = x.get("risk_review") or {}
        if x.get("action") == "BUY" or rr:
            size = f"{x.get('ai_size_pct')}% x5 -> {rr.get('original_size_pct', x.get('size_pct'))}% -> {x.get('size_pct')}%"
            d["buys"].append((r["trigger_type"], x["symbol"], rr.get("verdict"), size))
for e in con.execute("select * from events where error like 'gate:%' and created_utc>=?", (args.since,)):
    days[day(e["created_utc"])]["held"].append(e["error"][5:])
for w in con.execute("select * from kline_watches where created_utc>=?", (args.since,)):
    text = f"{w['symbol']} {w['timeframe']} {w['condition']}"
    days[day(w["created_utc"])]["set"].append(text)
    if w["triggered_utc"]:
        days[day(w["triggered_utc"])]["fired"].append(f"{w['triggered_utc'][11:16]} {text}")
for o in con.execute("select * from orders where is_replay=0 and created_utc>=?", (args.since,)):
    f = con.execute(
        "select sum(cast(filled_qty as real)*cast(fill_price as real)), sum(cast(commission as real))"
        " from order_fills where order_ref=? and superseded=0",
        (o["order_ref"],),
    ).fetchone()
    fee = f", fee {f[1]:.2f} = {f[1] / f[0] * 100:.2f}% of {f[0]:.2f}" if f[0] and f[1] is not None else ""
    text = f"{o['action']} {o['filled_qty']}/{o['quantity']} {o['symbol']} @ {o['avg_fill_price']} {o['status']}{fee}"
    days[day(o["created_utc"])]["orders"].append(text)

for name in sorted(k for k in days if k >= args.since):
    d = days[name]
    runs = collections.Counter(d["runs"])
    n = runs["SCHEDULED_REVIEW"]
    print(f"== {name} (New York)")
    print(f"  AI runs {len(d['runs'])} {dict(runs)}, not OK {dict(collections.Counter(d['failed']))}")
    print(f"  held back for the review {dict(collections.Counter(d['held']))}")
    per = f", {len(d['fired']) / n:.2f} fired per review (replay: 0.26 to 0.50)" if n else ""
    print(f"  reviews {n}, watches set {len(d['set'])}, fired {len(d['fired'])}{per}")
    for key in ("set", "fired", "buys", "orders"):
        for x in d[key]:
            print(f"    {key}: {x}")
