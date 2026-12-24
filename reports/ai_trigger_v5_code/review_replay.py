"""Replay every hourly review of one past day with the real AI, on a scratch copy of an archived desk.db.
No broker, no orders. Run it from a scratch worktree: it has no key file, so no fallback model can answer.
The old desk's watches, notes and runs are removed from the copy. Flat account, HK$10,000 practice size.
A watch the AI sets is really stored in the copy, so later reviews of the day see it.
Usage: python review_replay.py <archive desk.db> <out dir> <YYYY-MM-DD> <copy of prices dir> <live desk.db>
[max reviews]. The live database is opened read-only, for the practice account's cost table."""

import datetime as dt
import json
import os
import pathlib
import sqlite3
import sys
import time
from decimal import Decimal

for name in [n for n in os.environ if n.startswith(("CLAUDE", "ANTHROPIC"))]:
    del os.environ[name]  # use the normal CLI login, like the desk

import watch_score  # noqa: E402

from event_desk import agent, backfill, llm, settings  # noqa: E402
from event_desk import store as store_mod  # noqa: E402
from event_desk import trigger_gate as g  # noqa: E402
from event_desk.backfill_types import BackfillContext, Bar  # noqa: E402
from event_desk.market_data import MarketDataService  # noqa: E402

assert (settings.ROOT / ".git").is_file(), "run from a scratch worktree, not from the main checkout"
src, out, day = sys.argv[1], pathlib.Path(sys.argv[2]), dt.date.fromisoformat(sys.argv[3])
settings.PRICES = pathlib.Path(sys.argv[4])
max_reviews = int(sys.argv[6]) if len(sys.argv) > 6 else 99
out.mkdir(parents=True, exist_ok=True)
db = out / f"{day}.db"
a, b = sqlite3.connect(f"file:{src}?mode=ro", uri=True), sqlite3.connect(db)
a.backup(b)
for table in ("kline_watches", "tool_calls", "research_runs"):
    b.execute(f"delete from {table}")
b.commit()
a.close()
b.close()

cfg = settings.load()
pol = g.policy(cfg)
official = {s.lower() for s in cfg["llm"]["high_impact_sources"]}
max_age = dt.timedelta(minutes=float(cfg["news"]["max_ai_news_age_minutes"]))
cutoff = float(cfg["execution"].get("new_position_cutoff_minutes", 30))
st = store_mod.DeskStore(db)
bars = watch_score.load(src)
real_tool = agent._run_event_tool


def tool(**kw):  # a replay refuses to set watches; in this scratch copy they are allowed
    if kw["name"] in ("set_kline_watch", "cancel_kline_watch"):
        kw["is_replay"] = False
    return real_tool(**kw)


agent._run_event_tool = tool

live = sqlite3.connect(f"file:{sys.argv[5]}?mode=ro", uri=True)
desk_run = json.loads(live.execute("select value_json from desk_control where key='DESK_RUN'").fetchone()[0])
live.close()
real_costs = agent.practice.trading_costs
# a replay shows costs without the practice multiplier (x5); the live review shows them with it
agent.practice.trading_costs = lambda nlv, _run, c, most: real_costs(nlv, desk_run, c, most)
print(json.dumps({"day": str(day), "costs": agent.practice.trading_costs("1276.57", None, cfg, 25)}), flush=True)


def fresh(e):  # the desk drops old news before the gate
    if e["event_type"] != "NEWS" or not e.get("published_utc"):
        return True
    return settings.parse_utc(e["received_utc"]) - settings.parse_utc(e["published_utc"]) <= max_age


def quote_at(when):
    def quote(sym):
        seq = [
            Bar(t, *(Decimal(str(x[k])) for k in ("open", "high", "low", "close")), "5m")
            for t, x in bars.get((sym.upper(), "5m"), [])
        ]
        return backfill.bar_quote(sym, seq, when)

    return quote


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
    cash = {"NetLiquidation": "1276.57", "AvailableFunds": "1276.57", "TotalCashValue": "1276.57"}
    snap = {
        "source": "ibkr_paper",
        "connection_status": "CONNECTED",
        "taken_utc": when.isoformat(),
        "positions": [],
        "open_orders": [],
        "values": cash,
    }
    model = llm.select_model(cfg, trigger_type="SCHEDULED_REVIEW", market_session="RTH")
    t0 = time.time()
    r = agent.run_research(
        event={**st.get_event(eid), "replay_mode": 1},
        store=st,
        market_data=MarketDataService(store=st),
        holdings_snapshot=snap,
        cfg=cfg,
        is_replay=True,
        backfill=BackfillContext(exit_plans={}, quote_fn=quote_at(when)),
        caller=llm.make_caller(cfg, model_override=model),
    )
    res = {
        "when": when.isoformat(),
        "items": len(shown["items"]),
        "sec": round(time.time() - t0),
        "model": r.get("model"),
    }
    res |= {k: r.get(k) for k in ("status", "errors", "no_trade_reason")}
    res["decisions"] = [
        {k: d.get(k) for k in ("symbol", "action", "size_pct", "playbook", "rationale")}
        for d in r.get("decisions") or []
    ]
    res["tools"] = [
        (c.get("tool_name"), c.get("status"), c.get("args"), str(c.get("result_summary"))[:200])
        for c in r.get("tool_calls") or []
    ]
    print(json.dumps(res, ensure_ascii=False, default=str), flush=True)
    prev, done = when, done + 1
