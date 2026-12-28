"""No-edge simulation of the candidate tests for an event portfolio. Assumed numbers (not measured on earnings): events cluster in 4 seasons a year,
hold 60 days, own noise 2.2% a day, one shared 'theme' factor of 0.4% a day that every event stock loads on and that is not in the regression."""
import numpy as np,time,sys
from lagcheck_real import boot
from mc_lag import nwt,LAGS
rng=np.random.default_rng(3);T=1511;H=60;t0=time.time();R=int(sys.argv[1]);Q={}
def add(k,v):Q.setdefault(k,[]).append(v)
def clt(y,g):  # cluster-robust t of a mean
    u=y-y.mean();G=np.unique(g,return_inverse=True)[1];s=np.bincount(G,u);n=len(s);return y.mean()/np.sqrt((s**2).sum()*n/(n-1))*len(y)
for r in range(R):
    m=.0105*rng.standard_normal(T)+.0004;th=.004*rng.standard_normal(T)
    season=(np.arange(T)%63)<25;p=np.where(season,2.0,.3);cnt=rng.poisson(p);cnt[T-H-1:]=0;t=np.repeat(np.arange(T),cnt);n=len(t)
    beta=rng.normal(1.1,.4,n);S=np.zeros(T);K=np.zeros(T);ar=np.empty(n)
    for i in range(n):
        s=slice(t[i]+1,t[i]+1+H);x=beta[i]*m[s]+th[s]+.022*rng.standard_t(4,H)/2**.5;S[s]+=x;K[s]+=1;ar[i]=(x-1.1*m[s]).sum()
    on=K>0;x=S[on]/K[on];mm=m[on];q,_=nwt(x[None],mm[None])
    for i,L in enumerate(LAGS):add(f'calendar-time portfolio, Newey-West lag {L}',(abs(q[i][0])>1.96,q[i][0]>1.645))
    for b in(21,63,126):_,pp,_=boot(x,mm,999,b);add(f'calendar-time portfolio, block bootstrap {b} days',(pp<.025 or pp>.975,pp<.05))
    for l,v in(('per-event average, events treated as independent',ar.mean()/ar.std(ddof=1)*n**.5),('per-event average, clustered by entry month',clt(ar,t//21)),('per-event average, clustered by entry quarter',clt(ar,t//63))):add(l,(abs(v)>1.96,v>1.645))
print(f'{R} runs of 6 years, about {n} events each. False positive rate in %: two-sided (nominal 5) / one-sided (nominal 5)')
for k,v in Q.items():print(f'  {k:55s} {100*np.mean([a for a,_ in v]):5.1f} / {100*np.mean([b for _,b in v]):5.1f}')
print('%.0f s'%(time.time()-t0))
