import re,sys; src=open(__file__.replace('watch.py','deskev.py')).read().split("G=collections.defaultdict(list)")[0]; exec(src)
rows=[]
for r in runs:
    if r['trigger_type']!='KLINE_WATCH': continue
    for d in json.loads(r['decisions_json'] or '[]'):
        f=fwd(d['symbol'],P(r['completed_utc'])) if d['symbol'] not in EXC else None
        if f: rows.append((str(f['day']),d['symbol'],d['action'],round(100*f['rc'],2)))
b=[x for x in rows if x[2]=='BUY'];h=[x for x in rows if x[2]!='BUY']; print('watch BUYs',b); print('HOLD by day',{k:round(st.mean(x[3] for x in h if x[0]==k),2) for k in sorted({x[0] for x in h})})
# permutation within day
random.seed(1);obs=st.mean(x[3] for x in b)-st.mean(x[3] for x in h);cnt=0;N=20000
by=collections.defaultdict(list)
for x in rows: by[x[0]].append(x)
kb={k:sum(x[2]=='BUY' for x in v) for k,v in by.items()}
for _ in range(N):
    B_=[];H_=[]
    for k,v in by.items():
        z=[x[3] for x in v];random.shuffle(z);B_+=z[:kb[k]];H_+=z[kb[k]:]
    cnt+=st.mean(B_)-st.mean(H_)>=obs
print('BUY minus HOLD',round(obs,2),'within-day permutation p (one-sided)',cnt/N)
