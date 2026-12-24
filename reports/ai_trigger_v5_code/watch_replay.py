"""What does the AI do after a watch fires? Sends every fired watch of a review replay to the real AI, as the live desk
would, at the minute it fired. Works on a copy of the replay's database; no broker, no orders.
Usage: python watch_replay.py <replay .db of one day> <out .db> <database with the 5m bars> <copy of prices dir>
<live desk.db>. One JSON line per fired watch, with the fund's later return (watch_score rules, before costs)."""

import json
import statistics as st
import sys
import time

import replay_common as rc
import watch_score as ws

from event_desk import calendar, watches

rc.copy_db(sys.argv[1], sys.argv[2])
desk = rc.Desk(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
cutoff = float(desk.cfg["execution"].get("new_position_cutoff_minutes", 30))
funds = sorted({s for s, _ in desk.bars})
con = desk.store._conn
con.execute("update kline_watches set status='ACTIVE', triggered_utc=null, trigger_event_id=null")
con.execute("delete from events where event_type='KLINE_WATCH'")
con.commit()
fired = [(t, w) for w in desk.store.list_kline_watches(status="ACTIVE", limit=200) if (t := ws.trigger(w, desk.bars))]
for when, w in sorted(fired, key=lambda x: (x[0], x[1]["watch_id"])):
    seq = [b for t, b in desk.bars[w["symbol"], w["timeframe"]] if t + ws.STEP[w["timeframe"]] <= when][-80:]
    ev = watches.evaluate_watch(w, seq)
    ok, eid = desk.store.trigger_kline_watch(
        watch_id=w["watch_id"],
        trigger_price=ev.get("trigger_price") or "0",
        bar_utc=ev.get("bar_utc") or when.isoformat(timespec="seconds"),
        detail=ev.get("detail") or "",
        now_utc=when,
        market_session="RTH",
    )
    assert ok, w["watch_id"]
    t0 = time.time()
    res = {"when": when.isoformat(), "symbol": w["symbol"], "condition": w["condition"], "note": w["note"]}
    res["in_cutoff"] = calendar.new_position_cutoff(when, cutoff).in_cutoff
    res |= rc.summary(desk.ask(eid, "KLINE_WATCH", when)) | {"sec": round(time.time() - t0)}
    for name, nxt in (("close", False), ("next_close", True)):
        x = ws.ret(w["symbol"], when, desk.bars, nxt)
        every = [y for f in funds if (y := ws.ret(f, when, desk.bars, nxt)) is not None]
        res[name] = x
        res[name + "_excess"] = x - st.mean(every) if x is not None and len(every) >= 10 else None
    print(json.dumps(res, ensure_ascii=False, default=str), flush=True)
