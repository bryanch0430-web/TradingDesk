"""Random-entry placebo on real stocks, 2000-2020 development files only. NOT an earnings rule: entry day and stock are drawn at random.
Question: are Newey-West t-statistics of overlapping 40-60 day portfolios well calibrated on real return dynamics, and how large is the noise in alpha?
Prints only calibration numbers and noise sizes, never a return of a stock or of a rule. Benchmark = equal weight of the same stocks, so expected alpha is 0 by construction."""
import _env,json,glob,sys,time,datetime as dt,numpy as np
from mc_lag import nwt,LAGS
e=_env.e;t0=time.time();T=e.T;rng=np.random.default_rng(11);N=int(sys.argv[1])
fs=sorted(glob.glob(_env.W+'/data/research/sp/raw/*.json'));fs=[fs[i] for i in rng.permutation(len(fs))[:N]];C=np.full((T,len(fs)),np.nan)
for j,f in enumerate(fs):
    try:r=json.load(open(f))['chart']['result'][0]
    except Exception:continue
    g=r['meta'].get('gmtoffset') or -18000;c=r['indicators']['quote'][0]['close'];assert max(r['timestamp'])<1609459200
    for t,v in zip(r['timestamp'],c):
        d=(dt.datetime(1970,1,1)+dt.timedelta(seconds=t+g)).date().isoformat()
        if v and d in e.IX:C[e.IX[d],j]=v
X=np.full(C.shape,np.nan);X[1:]=C[1:]/C[:-1]-1;X[np.abs(X)>.6]=np.nan
print(f'{len(fs)} stock files drawn, {np.isfinite(X).any(0).sum()} usable, load {time.time()-t0:.0f} s')
R=1000
for lab,a,z in(('2000-2014','2000-02-01','2014-12-31'),('2015-2020','2015-01-01','2020-12-31')):
    i0,i1=np.searchsorted(e.D,[a,z]);i1+=e.D[i1]==z;Y=X[i0:i1];n=len(Y);ok=np.isfinite(Y).mean(0)>.98;Y=np.nan_to_num(Y[:,ok]);M=Y.shape[1];ew=Y.mean(1);spy=e.SPY[i0:i1]
    for k in(5,20,50):
        P=np.zeros((R,n))
        for r in range(R):
            for s in range(k):
                q=n//40+2;L=rng.integers(40,61,q);L[0]=rng.integers(1,61);P[r]+=Y[np.arange(n),np.repeat(rng.integers(0,M,q),L)[:n]]
        P/=k;q,al=nwt(P,np.broadcast_to(ew,P.shape));sd=al.std();yrs=n/252
        print(f"{lab} {M} stocks k={k:2d} vs EW: "+' | '.join(f"L{L}: {100*(abs(q[i]-q[i].mean())>1.96).mean():4.1f}/{100*(q[i]>1.645).mean():4.1f} sd {q[i].std():.2f}" for i,L in enumerate(LAGS))+f" | SE of alpha {25200*sd:.1f}%/y; smallest true alpha found with 80% power, one-sided 5%: {2.486*25200*sd:.0f}%/y = {2.486*25200*sd*50/252:.1f}% per 50-day trade",flush=True)
print('%.0f s'%(time.time()-t0))
