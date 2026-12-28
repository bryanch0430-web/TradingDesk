"""Own simulations. (a) size of the daily-portfolio alpha test at lag 0/10/21/63 when events cluster in earnings seasons and share a factor; (b) per-event t-test; (c) random picks of real member stocks 2015-2020: SE of alpha, checked against vol/sqrt(k)."""
from env import *
import time,math
t0=time.time()
def nwt(y,m,Ls):
    X=np.column_stack([np.ones(len(y)),m]);XtX=np.linalg.inv(X.T@X);b=XtX@X.T@y;u=X*(y-X@b)[:,None];out=[]
    for L in Ls:
        G=u.T@u
        for k in range(1,L+1):
            g=u[k:].T@u[:-k];G=G+(1-k/(L+1))*(g+g.T)
        out.append(b[0]/math.sqrt((XtX@G@XtX)[0,0]))
    return out,b[0]
y=np.random.default_rng(9).normal(size=1500);m=np.random.default_rng(8).normal(size=1500);a,_=nwt(y,m,[10]);print('own t vs engine.alpha',a[0]-e.alpha(y,m)[1])
import statsmodels.api as sm;q=sm.OLS(y,sm.add_constant(m)).fit(cov_type='HAC',cov_kwds={'maxlags':10,'use_correction':False});print('statsmodels gap',q.tvalues[0]-e.alpha(y,m)[1])
Ls=[0,10,21,63]
def world(g,T=1512,hold=60,fac=.004,ev=60,idio=.02):
    "6 years; about ev events a quarter, most in a 20-day season; common factor hits only event stocks"
    days=[]
    for qtr in range(0,T,63):
        n=g.poisson(ev);d=qtr+np.where(g.random(n)<.8,g.integers(5,26,n),g.integers(0,63,n));days+=[x for x in d if x<T-hold]
    days=np.array(days);F=g.normal(0,fac,T);R=np.zeros(T);cnt=np.zeros(T);evr=np.zeros(len(days))
    for i,d in enumerate(days):
        x=g.normal(0,idio,hold)+F[d:d+hold];R[d:d+hold]+=x;cnt[d:d+hold]+=1;evr[i]=x.sum()
    k=cnt>=5;return R[k]/cnt[k],evr
for fac in(0.,.004):
    g=np.random.default_rng(5);n=700;tt=[];pe=[]
    for _ in range(n):
        r,ev=world(g,fac=fac);tt.append(nwt(r,g.normal(0,.01,len(r)),Ls)[0]);pe.append(ev.mean()/(ev.std(ddof=1)/math.sqrt(len(ev))))
    tt=np.array(tt);pe=np.array(pe);print(f'shared factor {100*fac:.1f}%/day, {n} runs: two-sided 5% / one-sided 5% false positives:',' '.join(f'L{L}: {100*(abs(tt[:,i])>1.96).mean():.1f}/{100*(tt[:,i]>1.645).mean():.1f}' for i,L in enumerate(Ls)),f'| per-event independent {100*(abs(pe)>1.96).mean():.1f}/{100*(pe>1.645).mean():.1f} | simulation error +-{100*math.sqrt(.05*.95/n):.1f}')
z=np.load(OUT/'panel.npz');A,M=z['A'],z['M'];C=A[...,3];DV=np.nan_to_num(A[...,5]);pc=np.vstack([np.full((1,C.shape[1]),np.nan),C[:-1]]);r=(C+.7*DV)/pc-1
k=np.nonzero(e.YEARFRAC>=2015)[0];ok=M[k].all(0)&~np.isnan(r[k]).any(0);R=r[np.ix_(k,np.nonzero(ok)[0])];EW=R.mean(1);print('stocks present 2015-2020 throughout',R.shape[1])
idio=(R-EW[:,None]).std(0);print('average idiosyncratic volatility %.0f%% a year -> SE of alpha by formula: k=5 %.1f, k=20 %.1f, k=50 %.1f points a year'%(100*idio.mean()*252**.5,*(100*math.sqrt((idio**2).mean()*252/kk/6) for kk in(5,20,50))))
g=np.random.default_rng(3)
for kk in(5,20,50):
    al=[];ts=[]
    for _ in range(600):
        P=np.zeros(len(k))
        for s in range(kk):
            off=g.integers(0,50);p=0
            while p<len(k):
                n=off if p==0 and off else 50;P[p:p+n]+=R[p:p+n,g.integers(R.shape[1])];p+=n
        t,a=nwt(P/kk,EW,Ls[1:3]);al.append(a*252e2);ts.append(t)
    ts=np.array(ts);sd=np.std(al);print(f'k={kk}: SE of alpha {sd:.1f}/yr; edge found 80% of the time, one-sided 5%: {2.487*sd:.0f}%/yr = {2.487*sd*50/252:.1f}% per 50-day trade; one-sided 2.5%: {2.80*sd:.0f}%/yr | false positives L10 {100*(abs(ts[:,0])>1.96).mean():.1f} L21 {100*(abs(ts[:,1])>1.96).mean():.1f}')
print('seconds %.0f'%(time.time()-t0))
