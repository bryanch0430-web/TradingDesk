"""Replay every hourly review of one past day with the real AI, on a scratch copy of an archived desk.db.
No broker, no orders. Run it from a scratch worktree: it has no key file, so no fallback model can answer.
The old desk's watches, notes and runs are removed from the copy. Flat account, HK$10,000 practice size.
A watch the AI sets is really stored in the copy, so later reviews of the day see it.
Usage: python review_replay.py <archive desk.db> <out dir> <YYYY-MM-DD> <copy of prices dir> <live desk.db>
[max reviews]. The live database is opened read-only, for the practice account's cost table."""

import datetime as dt
import json
import pathlib
import sys
import time

import replay_common as rc
import watch_score

from event_desk import settings
from event_desk import trigger_gate as g

src, out, day = sys.argv[1], pathlib.Path(sys.argv[2]), dt.date.fromisoformat(sys.argv[3])
max_reviews = int(sys.argv[6]) if len(sys.argv) > 6 else 99
db = out / f"{day}.db"
rc.copy_db(src, db, clear=("kline_watches", "tool_calls", "research_runs"))
desk = rc.Desk(db, src, sys.argv[4], sys.argv[5])
cfg, st, bars = desk.cfg, desk.store, desk.bars
pol = g.policy(cfg)
official = {s.lower() for s in cfg["llm"]["high_impact_sources"]}
max_age = dt.timedelta(minutes=float(cfg["news"]["max_ai_news_age_minutes"]))
cutoff = float(cfg["execution"].get("new_position_cutoff_minutes", 30))
print(json.dumps({"day": str(day), "costs": desk.costs}), flush=True)


def fresh(e):  # the desk drops old news before the gate
    if e["event_type"] != "NEWS" or not e.get("published_utc"):
        return True
    return settings.parse_utc(e["received_utc"]) - settings.parse_utc(e["published_utc"]) <= max_age


prev = dt.datetime.combine(day - dt.timedelta(days=1), dt.time(15), settings.NY).astimezone(dt.timezone.utc)
done = 0
for hhmm in pol["times"]:
    when = dt.datetime.combine(day, hhmm, settings.NY).astimezone(dt.timezone.utc)
    if g.due_slot(pol, when, cutoff) is None or done >= max_reviews:
        continue
    for w in st.list_kline_watches(status="ACTIVE", limit=50):
        t = watch_score.trigger(w, bars)
        if t and t <= when:
            st._conn.execute("update kline_watches set status='TRIGGERED' where watch_id=?", (w["watch_id"],))
        elif w["expires_utc"] <= when.isoformat():
            st._conn.execute("update kline_watches set status='EXPIRED' where watch_id=?", (w["watch_id"],))
    st._conn.commit()
    rows = st._conn.execute(
        "select * from events where event_type in ('NEWS','KLINE_ALERT','MTF_SETUP') and replay_mode=0"
        " and received_utc>? and received_utc<=? order by received_utc desc",
        (prev.isoformat(timespec="seconds"), when.isoformat(timespec="seconds")),
    ).fetchall()
    evs = [e for e in map(st._row_to_event, rows) if g.gate_reason(e, set(), official) and fresh(e)]
    if not evs:  # the old desk was off: the review would have had nothing to read
        print(json.dumps({"when": when.isoformat(), "skipped": "no events"}), flush=True)
        continue
    shown = g.digest(evs, when, pol["digest_items"], pol["digest_age"])
    slot = f"{day} {hhmm:%H:%M}"
    eid = st.ingest_scheduled_review(
        dedupe_key=f"review:test:{slot}",
        symbols=g.review_symbols([], shown["mentions"], [e.symbol for e in cfg["etfs"]]),
        headline=f"[定時總覽 {slot} ET] {len(shown['items']) + shown['not_shown']} 則待審訊號，持倉 0 檔",
        payload={"slot_et": slot, "held": [], "digest": shown},
        now_utc=when,
        market_session="RTH",
    )
    t0 = time.time()
    r = desk.ask(eid, "SCHEDULED_REVIEW", when)
    res = {"when": when.isoformat(), "items": len(shown["items"]), "sec": round(time.time() - t0)} | rc.summary(r)
    print(json.dumps(res, ensure_ascii=False, default=str), flush=True)
    prev, done = when, done + 1
