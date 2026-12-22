# Event study on the desk's own 5m bars (read-only). Entry = open of first 5m RTH bar starting at/after decision time.
import sqlite3,json,collections,datetime as dt,random,bisect,statistics as st
from zoneinfo import ZoneInfo
NY=ZoneInfo("America/New_York"); EXC={'TQQQ','SQQQ','QQQ','QQQM','QLD','QID','PSQ'}
c=sqlite3.connect("file:data/desk/desk.db?mode=ro",uri=True); c.row_factory=sqlite3.Row
P=lambda s: dt.datetime.fromisoformat(s.replace('Z','+00:00'))
bars=collections.defaultdict(dict)
for r in c.execute("select symbol,bar_utc,open,high,low,close,source from mtf_bars where timeframe='5m' and symbol not in ('TQQQ','SQQQ')"):
    t=P(r['bar_utc']); n=t.astimezone(NY)
    if not(n.weekday()<5 and dt.time(9,30)<=n.time()<dt.time(16,0)): continue
    d=bars[r['symbol']]
    if t in d and r['source']!='ibkr_paper': continue
    d[t]=tuple(float(r[k]) for k in('open','high','low','close'))
B={s:(sorted(d),d) for s,d in bars.items()}
cov=collections.Counter((s,t.astimezone(NY).date()) for s,d in bars.items() for t in d)
days=sorted({k[1] for k in cov}); 
print('bars/day coverage (UPRO, TNA, ERY):',{str(d):(cov[('UPRO',d)],cov[('TNA',d)],cov[('ERY',d)]) for d in days})
def fwd(s,t):
    if s not in B: return None
    ts,d=B[s]; i=bisect.bisect_left(ts,t)
    if i>=len(ts) or (ts[i]-t).total_seconds()>600: return None
    e=d[ts[i]][0]; day=ts[i].astimezone(NY).date()
    same=[x for x in ts[i:i+90] if x.astimezone(NY).date()==day]
    if (same[-1].astimezone(NY).hour,same[-1].astimezone(NY).minute)<(15,50): return None
    r1=d[same[min(11,len(same)-1)]][3]/e-1; rc=d[same[-1]][3]/e-1
    nx=[x for x in ts[i:] if x.astimezone(NY).date()>day]
    r_no=d[nx[0]][0]/e-1 if nx and nx[0].astimezone(NY).time()==dt.time(9,30) else None
    lo=min(d[x][2] for x in same)/e-1
    return dict(day=day,r1=r1,rc=rc,no=r_no,mae=lo)
def show(name,L):
    L=[x for x in L if x]
    if not L: print(name,'n=0');return
    byday=collections.defaultdict(list)
    for x in L: byday[x['day']].append(x['rc'])
    dm=[st.mean(v) for v in byday.values()]
    t=st.mean(dm)/(st.stdev(dm)/len(dm)**.5) if len(dm)>2 and st.stdev(dm)>0 else float('nan')
    no=[x['no'] for x in L if x['no'] is not None]
    print(f"{name:42s} n={len(L):4d} days={len(byday)} +1h {100*st.mean(x['r1'] for x in L):+.2f}% close {100*st.mean(x['rc'] for x in L):+.2f}% (hit {100*sum(x['rc']>0 for x in L)/len(L):.0f}%) nextopen {100*st.mean(no) if no else float('nan'):+.2f}% day-mean {100*st.mean(dm):+.2f}% t~{t:+.1f} MAE med {100*st.median(x['mae'] for x in L):.2f}%")
runs=c.execute("select research_id,event_id,trigger_type,trigger_source,as_of_utc,completed_utc,decisions_json from research_runs where is_replay=0 and status='OK'").fetchall()
ev={r['event_id']:json.loads(r['payload_json']) for r in c.execute("select event_id,payload_json from events")}
G=collections.defaultdict(list)
for r in runs:
    if not r['completed_utc']: continue
    t=P(r['completed_utc']); p=ev.get(r['event_id'],{})
    for d in json.loads(r['decisions_json'] or '[]'):
        s=d['symbol']; 
        if s in EXC: continue
        f=fwd(s,t)
        if not f: continue
        a=d['action']; 
        if d.get('blocked_reason'): a='GATED'
        G[f"decision {a}"].append(f)
        if a!='SELL':
            if r['trigger_type'] in('MTF_SETUP',): G[f"MTF {p.get('setup_code')}"].append(f)
            if r['trigger_type']=='KLINE_WATCH': G["WATCH fired"].append(f); G[f"WATCH -> {a}"].append(f)
            if r['trigger_type']=='KLINE_ALERT':
                for al in p.get('alerts',[]): G[f"DAILY {al['bias']}"].append(f)
            if r['trigger_type']=='NEWS': G['NEWS (all mapped funds, both sides)'].append(f)
for k in sorted(G): show(k,G[k])
# same-time control for the actual BUY decisions: same symbol, same day, random RTH entry; and same time, mean of all funds same side
buy=[(d['symbol'],P(r['completed_utc'])) for r in runs for d in json.loads(r['decisions_json'] or '[]') if d['action']=='BUY' and not d.get('blocked_reason')]
print('\nBUYs: entry->same-day close, vs average RTH entry in same fund same day')
diff=[]
for s,t in sorted(buy,key=lambda x:x[1]):
    f=fwd(s,t)
    if not f: print(s,t,'no bars');continue
    ts,d=B[s]; same=[x for x in ts if x.astimezone(NY).date()==f['day'] and x.astimezone(NY).time()<dt.time(15,30)]; last=[x for x in ts if x.astimezone(NY).date()==f['day']][-1]
    ctl=st.mean(d[last][3]/d[x][0]-1 for x in same); diff.append(f['rc']-ctl)
    print(s,t.astimezone(NY).strftime('%m-%d %H:%M'),f"close {100*f['rc']:+.2f}% nextopen {100*f['no'] if f['no'] is not None else float('nan'):+.2f}% MAE {100*f['mae']:.2f}% | avg entry same fund-day {100*ctl:+.2f}%")
print('n',len(diff),'mean timing advantage %.2f%%'%(100*st.mean(diff)),'median %.2f%%'%(100*st.median(diff)))
