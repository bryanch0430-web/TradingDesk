"""S05 (nearest to the 52-week high): how many names tie at exactly 1.0 on a month-end, and what a different tie order does to the stored result."""
from env import *
import json,stocks
stocks.B=OUT;P=stocks.load();c0=e.IX['2000-01-03']
for k in('O','H','L','C','V','r','on','id'):P[k][:c0]=np.nan
P['DV'][:c0]=0;P['r'][c0]=np.nan;P['on'][c0]=np.nan;tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr
import round4 as q
sc=q.TR/q.rl(q.TR,252,'max');sc=np.where(q.M&~np.isnan(q.C),sc,np.nan);me=[t for t in np.nonzero(e.MEND)[0] if (~np.isnan(sc[t])).sum()>=100]
n=np.array([(sc[t]>=1).sum() for t in me]);yr=np.array([e.YEARFRAC[t] for t in me]);print('month-ends',len(me),'| with more than 5 names exactly at the high',int((n>5).sum()),f'= {100*(n>5).mean():.0f}% | median number tied',np.median(n),'| 2015-2020:',int((n[yr>=2015]>5).sum()),'of',int((yr>=2015).sum()))
g=np.random.default_rng(4);v=[]
for i in range(25):
    s2=sc-1e-12*g.random(sc.shape[1])[None,:]*0+np.where(sc>=1,1e-9*g.random(sc.shape),0)
    W5=q.mon(s2,5);st=np.nonzero(~np.isnan(W5).all(1))[0][0]+1;r=e.sim(P,W5,6400);o=[]
    for s in('DISC','VAL'):m=e.seg(s,st);z=e.stats(r,m);o+=[z['cagr'],z['t'],q.ew(r,m)[1]]
    v.append(o)
v=np.array(v);print('25 random tie orders. DISC CAGR %.1f to %.1f (t SPY %.1f to %.1f, t EW %.1f to %.1f) | VAL CAGR %.1f to %.1f (t SPY %.1f to %.1f, t EW %.1f to %.1f)'%tuple(x for c in range(6) for x in(v[:,c].min(),v[:,c].max())))
import strategies as s
r2=s.rsi(P,2);r2=np.where(q.M&~np.isnan(P['C']),r2,np.nan);k=[(r2[t]==0).sum() for t in range(c0+300,e.T)];print('S09: days with more than 5 names at RSI2 exactly 0: %.1f%%'%(100*np.mean(np.array(k)>5)))
# double counting check for the alert boundary
