import sqlite3,json,collections,datetime as dt,statistics as st,re
from zoneinfo import ZoneInfo
NY=ZoneInfo("America/New_York")
c=sqlite3.connect("file:data/desk/desk.db?mode=ro",uri=True); c.row_factory=sqlite3.Row
P=lambda s: dt.datetime.fromisoformat(s.replace('Z','+00:00'))
def pct(v,*q):
    v=sorted(v); return [round(v[min(len(v)-1,int(len(v)*x))],1) for x in q]
def rth(t):
    n=t.astimezone(NY); return n.weekday()<5 and dt.time(9,30)<=n.time()<dt.time(16,0)
# latency
by=collections.defaultdict(list); r2=[];dd=collections.defaultdict(list)
for r in c.execute("select trigger_type,trigger_source,latency_json,as_of_utc,completed_utc from research_runs where is_replay=0 and status='OK'"):
    L=json.loads(r['latency_json'] or '{}')
    if r['trigger_type']=='NEWS' and L.get('publish_to_receive_ms') is not None and L.get('received_utc') and rth(P(L['received_utc'])):
        by[r['trigger_source']].append(L['publish_to_receive_ms']/60000); by['ALL NEWS'].append(L['publish_to_receive_ms']/60000)
    if L.get('research_duration_ms'): dd[r['trigger_type']].append(L['research_duration_ms']/1000)
print('NEWS publish->receive minutes, RTH receipts: n, p25,p50,p75,p90')
for k,v in sorted(by.items(),key=lambda x:-len(x[1]))[:9]: print(' ',k,len(v),pct(v,.25,.5,.75,.9))
print('research seconds',{k:(len(v),pct(v,.5,.9)) for k,v in dd.items()})
# uptime per trading day in RTH: minutes having a CONNECTED snapshot
mins=collections.defaultdict(lambda:[set(),set()])
for r in c.execute("select taken_utc,connection_status s from holdings_snapshots"):
    t=P(r['taken_utc'])
    if rth(t):
        n=t.astimezone(NY); m=n.hour*60+n.minute
        mins[n.date()][0].add(m); 
        if r['s']=='CONNECTED': mins[n.date()][1].add(m)
tot=0;con=0
d=dt.date(2026,12,8)
while d<=dt.date(2026,12,21):
    if d.weekday()<5:
        a,b=mins[d]; late=len([m for m in b if m>=930]); tot+=390;con+=len(b)
        print(d,'RTH min with snapshot',len(a),'CONNECTED',len(b),'of 390; last 30min',late, 'first/last',(min(b)//60,min(b)%60,max(b)//60,max(b)%60) if b else None)
    d+=dt.timedelta(1)
print('uptime',con/tot)
# runs by session
s=collections.Counter()
for r in c.execute("select as_of_utc,decisions_json from research_runs where is_replay=0"):
    k='RTH' if rth(P(r['as_of_utc'])) else 'offhours'; s[k]+=1
print(s)
# BUYs: size/stop/notional, llm review
print('BUY decisions'); 
for r in c.execute("select research_id,trigger_type,trigger_source,as_of_utc,decisions_json from research_runs where decisions_json like '%BUY%' order by as_of_utc"):
    for x in json.loads(r['decisions_json']):
        if x.get('action')=='BUY' or (x.get('risk_review')):
            q=c.execute("select quote_snapshot_json,approved,planned_qty from risk_checks where research_id=? and symbol=?",(r['research_id'],x['symbol'])).fetchone()
            qs=(json.loads(q["quote_snapshot_json"] or "{}") or {}) if q else {}
            print(r['as_of_utc'][5:16],r['trigger_type'],x['symbol'],x['action'],'size',x.get('size_pct'),'stop',x.get('stop_pct'),'hd',x.get('holding_days'),x.get('playbook'),'conv',x.get('conviction'),(x.get('risk_review') or {}).get('verdict'),'ok',q and q['approved'],{k:qs.get(k) for k in('bid','ask','spread_bps','source')})
print(c.execute("select tool_name,count(*) from tool_calls group by 1 order by 2 desc").fetchall().__len__())
