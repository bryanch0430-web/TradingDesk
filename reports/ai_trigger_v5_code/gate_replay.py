"""Replay the trigger gate over an archived desk.db (read-only): AI runs saved and BUY decisions it would have held back.
Holdings at each moment are rebuilt from the recorded fills. Usage: python gate_replay.py <desk.db>"""
import sqlite3,json,sys,collections
from event_desk import trigger_gate as g, settings
c=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True);c.row_factory=sqlite3.Row
cfg=settings.load();off={s.lower() for s in cfg['llm']['high_impact_sources']}
fills=[(r['fill_utc'],r['symbol'],r['action'],float(r['filled_qty'])) for r in c.execute('select * from order_fills order by fill_utc')]
def held(t):
    q=collections.Counter()
    for u,s,a,n in fills:
        if u<=t:q[s]+=n if a=='BUY' else -n
    return {s for s,n in q.items() if n>0.001}
buys=collections.Counter(r[0] for r in c.execute("select event_id from risk_checks where action='BUY'"))
n=collections.Counter();b=collections.Counter();days=set();runs=collections.Counter();slots=set()
for r in c.execute("select e.*,r.research_id rid from events e join research_runs r using(event_id) where r.is_replay=0"):
    e=dict(r);e['symbols']=json.loads(e['symbols_json'] or '[]');e['payload']=json.loads(e['payload_json'] or '{}')
    w=g.gate_reason(e,held(e['received_utc']),off) or 'at once';n[w]+=1;b[w]+=buys[e['event_id']];days.add(e['received_utc'][:10])
print('runs by route',dict(n));print('BUY decisions by route',dict(b));t=sum(n.values())
print(f"{t} runs on {len(days)} days = {t/len(days):.0f} a day; at once {n['at once']} = {n['at once']/len(days):.0f} a day, plus at most 6 reviews")
arm=collections.Counter()  # BUYs that came from a watch, by the route of the run that had set the watch
for (rid,) in c.execute("select w.source_research_id from risk_checks k join research_runs r using(research_id) join events e on e.event_id=r.event_id join kline_watches w on w.watch_id=json_extract(e.payload_json,'$.watch_id') where k.action='BUY' and r.trigger_type='KLINE_WATCH'"):
    e=dict(c.execute("select e.* from events e join research_runs r using(event_id) where r.research_id=?",(rid,)).fetchone())
    e['symbols']=json.loads(e['symbols_json'] or '[]');e['payload']=json.loads(e['payload_json'] or '{}')
    arm[g.gate_reason(e,held(e['received_utc']),off) or 'at once']+=1
print('watch BUYs by the route of the run that set the watch',dict(arm))
