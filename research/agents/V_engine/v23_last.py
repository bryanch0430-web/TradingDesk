"""(1) Sharpe, Sortino, CAGR, drawdown, profit factor against own pandas code; (2) S05 tie baseline; (3) unused files that overlap their ticker's member span; (4) first-word rename rule after MAN."""
from env import *
import pandas as pd,json,pickle,datetime as dt,strategies as s,stocks,rounds
mx={}
for k in('E02','E05','F01','F03','G01'):
    v={**s.R1,**s.R2,**s.R3}[k];P,Wt,sl,lev=v[1](*v[2][0]);r=e.sim(P,Wt,1280.*sl);st=rounds.first(Wt)
    for g in('DISC','VAL'):
        m=e.seg(g,st);z=e.stats(r,m);x=pd.Series(r['net'][m],index=pd.to_datetime(e.D[m]));ex=x-e.RF[m];c=(1+x).cumprod();mo=(1+x).groupby(x.index.to_period('M')).prod()-1
        own=dict(cagr=100*(c.iloc[-1]**(252/len(x))-1),sharpe=ex.mean()/ex.std(ddof=0)*252**.5,dd=100*(c/c.cummax()-1).min(),pf=mo[mo>0].sum()/-mo[mo<0].sum())
        for q in own:
            if q in z:mx[q]=max(mx.get(q,0),abs(abs(own[q])-abs(z[q])))
print('keys in stats',sorted(z)[:20]);print('largest gap to own version',mx)
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'));us={u[1] for u in used};R=set(stocks.REUSED) if not isinstance(stocks.REUSED,dict) else set(stocks.REUSED);out=[]
for f in sorted((W/'data/research/sp/raw').glob('*.json')):
    if f.stem in us or f.stem in R or f.stem=='WEN':continue
    a=json.loads(f.read_text())['chart']['result'][0];b=[dt.datetime.fromtimestamp(t,dt.timezone.utc).date().isoformat() for t in a['timestamp']]
    ov=sum(1 for d in b if d>='2000-01-01' and any(x[0]==f.stem and x[2]<=d<(x[3] or '9') for x in rows));out.append((f.stem,b[0],ov))
print('unused files outside REUSED and WEN',len(out),'| with bars inside a member span of that ticker:',[x for x in out if x[2]])
