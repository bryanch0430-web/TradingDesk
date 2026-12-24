"""How does the real AI read the fee table? Asks it again about the live runs of 2026-12-24, 15:00-17:05 UTC,
with the code on PYTHONPATH: once from a scratch worktree of the old code, once from the new one.
Scratch copy only: no broker, no orders.
Usage: python fee_replay.py <live desk.db> <scratch .db> <copy of prices dir> <arm name> [dry]"""

import json
import pathlib
import sys

import replay_common as rc

from event_desk import agent, settings

live, copy, prices, arm = sys.argv[1:5]
pathlib.Path(copy).unlink(missing_ok=True)
rc.copy_db(live, copy)
desk = rc.Desk(copy, live, prices, live)
print(json.dumps({"arm": arm, "prompt": agent.PROMPT_VERSION, "costs": desk.costs}), flush=True)
rows = desk.store._conn.execute(
    "select event_id, trigger_type, started_utc from research_runs where is_replay=0"
    " and started_utc>='2026-12-24T15:00' and started_utc<'2026-12-24T17:05'"
    " and trigger_type in ('SCHEDULED_REVIEW','MTF_SETUP','KLINE_WATCH') order by started_utc"
).fetchall()
if "dry" in sys.argv[5:]:
    final = {"outcome": "NO_TRADE", "market_view": "", "no_trade_reason": "dry", "decisions": []}
    reply = {"text": json.dumps({"final": final}), "models": ["dry"]}
    agent.llm.make_caller = lambda *_a, **_k: lambda *_x: reply
for eid, trigger, start in rows:
    ev = {**desk.store.get_event(eid), "received_utc": start}
    desk.store.get_event = lambda _e, _ev=ev: _ev
    out = rc.summary(desk.ask(eid, trigger, settings.parse_utc(start)))
    del desk.store.get_event
    out.pop("tools")
    out = {"arm": arm, "when": start[11:16], "trigger": trigger, **out}
    print(json.dumps(out, ensure_ascii=False, default=str), flush=True)
