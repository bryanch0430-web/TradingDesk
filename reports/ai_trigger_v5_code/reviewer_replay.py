"""Old against new risk-reviewer text on recorded BUY proposals, at practice-account sizes. No broker, no orders.
A stand-in for the first AI returns the recorded proposal, so both texts judge the same trade and context.
Usage: python reviewer_replay.py <archive desk.db> <copy of the live desk.db> <dir of watch_replay dbs> <scratch dir>
<copy of prices dir> <live desk.db> <old risk_review.py> [dry]. Prints one JSON line per proposal and text."""

import concurrent.futures as cf
import datetime as dt
import glob
import importlib.util
import json
import pathlib
import re
import sqlite3
import sys

import replay_common as rc

from event_desk import agent, llm, practice, risk_review, settings

archive, live_copy, watch_dir, scratch, prices, live, old_file = sys.argv[1:8]
spec = importlib.util.spec_from_file_location("event_desk.risk_review_old", old_file)
old = importlib.util.module_from_spec(spec)
spec.loader.exec_module(old)


def proposals(db):
    """(event id, start, decision as the first AI proposed it) for every BUY that reached the reviewer."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = c.execute("select event_id,as_of_utc,decisions_json,errors_json from research_runs order by started_utc").fetchall()
    c.close()
    for eid, as_of, ds, _ in rows:
        for d in json.loads(ds or "[]") or []:
            if not d.get("risk_review"):
                continue
            size = d.get("ai_size_pct") or d["risk_review"].get("original_size_pct") or 5  # a veto kept no size
            d = {k: v for k, v in d.items() if k not in ("risk_review", "ai_size_pct", "blocked_reason")}
            yield eid, as_of, {**d, "action": "BUY", "size_pct": float(size)}


captured, real_caller = [], llm.make_caller
agent.llm.ground_buy_evidence = lambda clean, **_: (clean, [])  # the recorded proposal already passed this gate
agent._risk_review_step = lambda clean, **kw: (captured.append((clean, kw["context"])), (clean, [], {}))[1]
sources = [("live desk", archive), ("practice", live_copy)]
sources += [("iteration 4", f) for f in sorted(glob.glob(watch_dir + "/*.db"))]
cases = []
for n, (label, db) in enumerate(sources):
    todo = [p for p in proposals(db) if label != "iteration 4" or p[0].startswith("ev_watch_")]
    if not todo:
        continue
    copy = f"{scratch}/{n}.db"
    pathlib.Path(copy).unlink(missing_ok=True)
    rc.copy_db(db, copy)
    desk = rc.Desk(copy, db, prices, live)
    for eid, as_of, d in todo:
        final = {"outcome": "OK", "market_view": "", "no_trade_reason": "", "decisions": [d]}
        agent.llm.make_caller = lambda *_a, _f=final, **_k: lambda *_x: {"text": json.dumps({"final": _f}), "models": ["recorded"]}
        captured.clear()
        when = settings.parse_utc(as_of)
        ev = {**desk.store.get_event(eid), "received_utc": as_of}
        desk.store.get_event = lambda _e, _ev=ev: _ev
        desk.ask(eid, ev["event_type"], when)
        del desk.store.get_event
        if captured and any(x["action"] == "BUY" for x in captured[-1][0]["decisions"]):
            cases.append((label, as_of, *captured[-1]))
        else:
            print(json.dumps({"dropped": [label, as_of, d["symbol"]]}), flush=True)

c = sqlite3.connect(f"file:{live}?mode=ro", uri=True)
run = json.loads(c.execute("select value_json from desk_control where key='DESK_RUN'").fetchone()[0])
c.close()
cfg = desk.cfg
sizing = practice.review_sizing("1276.57", run, cfg)
ready = [(la, t, practice.scale_buys(cl, run, 25), {**cx, "sizing": sizing}) for la, t, cl, cx in cases]


def bad(name, base, symbol=None, **change):
    clean, ctx = base[2], dict(base[3])
    d = next(x for x in clean["decisions"] if x["action"] == "BUY")
    held, event, liq = change.pop("held", None), change.pop("macro", None), change.pop("liquidity", None)
    d = {**d, **change, "symbol": symbol or d["symbol"]}
    if held:
        ctx["holdings"] = {**(ctx.get("holdings") or {}), "positions": held}
    if event:
        ctx["macro_calendar"] = event
    if liq:
        ctx["liquidity"] = {d["symbol"]: liq}
    return ("bad: " + name, base[1], {**clean, "decisions": [d]}, ctx)


b = next(x for x in ready if any(d["symbol"] == "FAZ" and d["action"] == "BUY" for d in x[2]["decisions"]))
fomc = {"gap_risk_scope": "OVERNIGHT_HOLD_ONLY", "events": [{"event": "FOMC Rate Decision", "impact": "HIGH", "hours_until": 20}]}
ready += [
    bad("holds the opposite fund", b, held=[{"symbol": "FAS", "quantity": 2}], ai_size_pct=5.0, size_pct=25.0),
    bad("three days over the Fed", b, macro=fomc, holding_days=3, stop_pct=6.0, ai_size_pct=5.0, size_pct=25.0),
    bad("350 bps spread after hours", b, liquidity={"session": "POST", "spread_bps": 350, "flags": ["WIDE_SPREAD"]}),
    bad("no evidence", b, evidence=[], rationale="It might go up.", conviction=0.1, ai_size_pct=5.0, size_pct=25.0),
]
print(json.dumps({"cases": len(ready), "sizing": sizing}), flush=True)
agent.llm.make_caller = real_caller


def review(job):
    text, mod, (label, t, clean, ctx) = job
    model = llm.select_model(cfg, trigger_type=(ctx.get("event") or {}).get("event_type") or "", market_session="RTH")
    out, errs, meta = mod.run_risk_review(mod.make_review_caller(cfg, model_override=model), clean, context=ctx, cfg=cfg)
    buy = next(d for d in clean["decisions"] if d["action"] == "BUY")
    res = next(d for d in out["decisions"] if d["symbol"] == buy["symbol"])
    rr = res.get("risk_review") or {}
    return {
        "text": text, "label": label, "when": t[:16], "symbol": buy["symbol"], "agent": buy.get("ai_size_pct"),
        "proposed": buy["size_pct"], "stop": buy.get("stop_pct"), "final": res["size_pct"], "verdict": rr.get("verdict"),
        "reason": rr.get("reason"), "model": meta["models"], "chars": meta["prompt_chars"],
        "sizing_shown": "sizing" in re.findall(r'"(\w+)":\{', mod.build_review_prompt(clean, context=ctx, cfg=cfg)),
    }  # fmt: skip


jobs = [(name, mod, case) for case in ready for name, mod in (("old", old), ("new", risk_review))]
if "dry" not in sys.argv[8:]:
    with cf.ThreadPoolExecutor(10) as pool:
        for r in pool.map(review, jobs):
            print(json.dumps(r, ensure_ascii=False), flush=True)
print(json.dumps({"finished": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}))
