"""Read-only: how much of each US session the desk was connected for, and whether it reached the same-day exit window.

Run from the repo root: python reports/ai_trigger_v5_code/coverage.py [first day] [last day]
"""

import datetime as dt
import glob
import json
import sqlite3
import sys

sys.path.insert(0, ".")
from event_desk import calendar as cal  # noqa: E402

TAIPEI = dt.timezone(dt.timedelta(hours=8))
MIN = dt.timedelta(minutes=1)

snaps = {}
for path in [*glob.glob("data/desk/archive/*/desk.db"), "data/desk/desk.db"]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    sql = "SELECT taken_utc, positions_json FROM holdings_snapshots WHERE connection_status = 'CONNECTED'"
    snaps.update({dt.datetime.fromisoformat(t): p for t, p in con.execute(sql)})
    con.close()
times = sorted(snaps)
# a minute counts as covered when a connected snapshot lies within 3 minutes of it
near = {int(t.timestamp() // 60) + d for t in times for d in range(-3, 4)}


def covered(start, end):
    first = int(start.timestamp() // 60)
    total = int((end - start) / MIN)
    return sum(m in near for m in range(first, first + total)), total


day = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 12, 7)
last_day = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.datetime.now(cal.NY).date()
rth = [0, 0]
print("day         session  exit window  last seen (Taipei)  funds still held")
while day <= last_day:
    if cal.is_trading_day(day):
        opened, closes = cal.session_bounds_utc(day)
        a, b = covered(opened, closes)
        x, y = covered(closes - 30 * MIN, closes - 2 * MIN)
        rth = [rth[0] + a, rth[1] + b]
        seen = [t for t in times if opened <= t < closes]
        last = f"{seen[-1].astimezone(TAIPEI):%H:%M}" if seen else "-"
        held = [p.get("symbol") for p in json.loads(snaps[seen[-1]] or "[]")] if seen else "not connected"
        print(f"{day}  {100 * a / b:5.0f}%  {x:2}/{y} min    {last:>6}              {held}")
    day += dt.timedelta(days=1)
print(f"connected for {100 * rth[0] / max(rth[1], 1):.0f}% of US market hours")
