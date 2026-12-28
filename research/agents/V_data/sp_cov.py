"""Lead's Yahoo S&P files: share of member-days without any Yahoo price by year; whether the member that is missing had left the market; reused symbols against the free Sharadar master. Dates only, no returns."""
import sys, json, csv, pathlib, numpy as np, pandas as pd, exchange_calendars as xc
B=pathlib.Path(sys.argv[1]); A3=sys.argv[2]; r=[x for x in list(csv.reader(open(B/'intervals.csv',encoding='utf8')))[1:]]
cal=xc.get_calendar('XNYS',start='2004-01-01',end='2020-12-31').sessions; D=cal[cal.month.isin([3,6,9,12])&(cal.day<=7)]; D=pd.DatetimeIndex([g.min() for _,g in pd.Series(D,index=D).groupby([D.year,D.month])])
rng={}
for f in (B/'raw').glob('*.json'):
    ts=json.loads(f.read_text())['chart']['result'][0]['timestamp']; assert max(ts)<1609459200
    rng[f.stem]=pd.DatetimeIndex(pd.to_datetime(ts,unit='s')).normalize()
print('files',len(rng),'missing list',len(json.loads((B/'missing.json').read_text())))
out=[]; 
for d in D:
    ds=str(d.date()); mem=[x for x in r if x[2]<=ds and (not x[3] or x[3]>ds)]; ok=[x[0] in rng and d in rng[x[0]] for x in mem]; out.append((d.year,len(mem),sum(ok)))
q=pd.DataFrame(out,columns=['y','n','ok']).groupby('y').sum(); print((100*q.ok/q.n).round(1).to_dict())
# who is missing: left index before 2021 vs still member
m=pd.read_csv(A3+'/vendor/shar_tickers_stocks.csv',dtype=str,keep_default_na=False); 
for c in('firstpricedate','lastpricedate'): m[c]=pd.to_datetime(m[c])
m['base']=m.ticker.str.replace(r'\d+$','',regex=True)
# reused symbols: member interval overlaps 2004-2020; Yahoo has data in the interval; but master says the holder of that symbol TODAY-chain (ticker without digits = latest holder) started after interval start
sus=[]
import re
stop=set('THE INC CORP CO LTD COMPANY CORPORATION INCORPORATED LIMITED PLC NEW COM HOLDINGS HOLDING GROUP DE'.split()); w=lambda s:[t for t in re.sub(r'[^A-Z0-9 ]','',s.upper().replace('-',' ')).split() if t not in stop][:1]
for x in r:
    a=max(x[2],'2004-01-01'); b=min(x[3] or '2020-12-31','2020-12-31')
    if a>=b or x[0] not in rng: continue
    t=rng[x[0]]; n=((t>=a)&(t<=b)).sum()
    if n<5: continue
    h=m[(m.base==x[0].replace('.',''))|(m.ticker==x[0])]; h=h[(h.firstpricedate<=b)&(h.lastpricedate>=a)]
    same=[w(z)==w(x[1]) for z in h.name]; cur=m[m.ticker==x[0]]
    curname=cur.name.iloc[0] if len(cur) else ''
    if curname and w(curname)!=w(x[1]): sus.append((x[0],x[1],a,b,int(n),curname,str(cur.firstpricedate.iloc[0].date()),list(h[h.ticker!=x[0]].name)[:2]))
S=pd.DataFrame(sus,columns=['sym','index member','from','to','yahoo_days','holder of the symbol now (master)','first price','other holders in window']); pd.set_option('display.width',250); pd.set_option('display.max_colwidth',42); print(len(S)); print(S.to_string())
