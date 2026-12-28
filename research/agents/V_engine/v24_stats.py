"""Own ratios with raw values printed (funds only), plus a rough rebuild of the Deflated Sharpe from the stored fund Sharpe values, plus the S05 tie baseline."""
from env import *
import pandas as pd,json,math,strategies as s,rounds
from statistics import NormalDist
n=0;worst=dict(cagr=0.,sharpe=0.,dd=0.,pf=0.,sortino=0.)
for k in('E02','E05','F01','F03','G01'):
    v={**s.R1,**s.R2,**s.R3}[k];P,Wt,sl,lev=v[1](*v[2][0]);r=e.sim(P,Wt,1280.*sl);st=rounds.first(Wt)
    for g in('DISC','VAL'):
        m=e.seg(g,st);z=e.stats(r,m);x=np.asarray(r['net'][m],float);rf=np.asarray(e.RF[m],float);ex=x-rf;c=np.cumprod(1+x)
        ym=pd.Series(1+x).groupby([d[:7] for d in e.D[m]]).prod()-1
        own=dict(cagr=100*(c[-1]**(252/len(x))-1),sharpe=float(np.mean(ex)/np.std(ex)*math.sqrt(252)),dd=100*float((c/np.maximum.accumulate(c)-1).min()),pf=float(ym[ym>0].sum()/-ym[ym<0].sum()),sortino=float(np.mean(ex)/math.sqrt(np.mean(np.minimum(ex,0)**2))*math.sqrt(252)))
        assert all(math.isfinite(own[q]) and math.isfinite(float(z[q])) for q in own),(k,g,own,{q:z[q] for q in own})
        for q in own:worst[q]=max(worst[q],abs(abs(own[q])-abs(float(z[q]))))
        n+=1
        if k in('E02','F01'):print(k,g,'own',{q:round(own[q],6) for q in own},'| engine',{q:round(float(z[q]),6) for q in own})
print('cells',n,'largest gap',worst)
H=json.load(open(W/'research/results/holdout_F01_F02.json',encoding='utf8'));print('holdout file keys',list(H)[:4] if isinstance(H,dict) else type(H))
hd=lambda k:next(v for a,v in (H.items() if isinstance(H,dict) else [(x[0],x[-1]) for x in H]) if a.startswith(k))
for k in('F01 主','F02 主'):
    z=hd(k);sh=z['sharpe'];ny=z.get('yrs',5.98);print(k,'stored Sharpe %.3f years %.2f -> Deflated Sharpe, normal-returns approximation, luck level 1.04: %.3f'%(sh,ny,NormalDist().cdf((sh-1.04)*math.sqrt(ny))))
