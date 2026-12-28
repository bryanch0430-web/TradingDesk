"""No-edge Monte Carlo. Is a 10-day lag enough for daily returns of a portfolio with 40-60 day overlapping holdings?
Portfolio day t = mean over k slots of beta_j(t)*market + noise. Slots are staggered, each trade lasts 40-60 days, true alpha = 0. No real data."""
import numpy as np,sys,time
rng=np.random.default_rng(20261228);LAGS=(0,10,21,63,126);t0=time.time()
def nwt(x,m):  # batched: rows = replications; same formula as engine.nw/alpha, checked below
    R,T=x.shape;mm=m-m.mean(1,keepdims=True);sxx=(mm**2).sum(1);b=(mm*(x-x.mean(1,keepdims=True))).sum(1)/sxx;a=x.mean(1)-b*m.mean(1);e=x-a[:,None]-b[:,None]*m
    w=(1/T-m.mean(1)[:,None]*mm/sxx[:,None])*e;out=[];S=(w*w).sum(1);k=0;g=[]
    for k in range(1,max(LAGS)+1):g.append(2*(w[:,k:]*w[:,:-k]).sum(1))
    for L in LAGS:out.append(a/np.sqrt(S+sum((1-k/(L+1))*g[k-1] for k in range(1,L+1))))
    return np.array(out),a
def port(R,T,k,hold=(40,61),drift=0.,hl=60,mgarch=True):
    if mgarch:
        lv=np.zeros((R,T));z=rng.standard_normal((R,T))
        for t in range(1,T):lv[:,t]=.98*lv[:,t-1]+.13*z[:,t]
        m=.01*np.exp(lv-.22)*rng.standard_normal((R,T))+.0003
    else:m=.01*rng.standard_normal((R,T))+.0003
    beta=np.empty((R,T));tot=np.zeros((R,T))
    for j in range(k):
        for r in range(R):
            n=T//hold[0]+2;L=rng.integers(*hold,n);L[0]=rng.integers(1,hold[1]);beta[r]=np.repeat(rng.normal(1.1,.4,n),L)[:T]
            if drift:DR[r]+=np.repeat(rng.normal(0,drift,n),L)[:T]/k
        tot+=beta*m+.022*rng.standard_t(4,(R,T))/2**.5
    return tot/k,m
if __name__=="__main__":
    # identity check against engine.alpha
    import _env;e=_env.e;x,m=port(5,1500,5);q,a=nwt(x,m);d=max(abs(q[LAGS.index(L)][i]-e.alpha(x[i],m[i],L)[1]) for i in range(5) for L in LAGS);print('batched t vs engine.alpha: max diff %.1e'%d)
    print('\nrejection rates in %, nominal: two-sided 5, one-sided upper 5 | sd of t (nominal 1)')
    R=int(sys.argv[1]) if len(sys.argv)>1 else 1500
    for lab,T,k,dr in(('6y k=5 pure noise',1511,5,0),('6y k=20 pure noise',1511,20,0),('15y k=5 pure noise',3775,5,0),
                       ('6y k=5 each trade has its own drift sd 5bp/day',1511,5,.0005),('6y k=20 each trade has its own drift sd 5bp/day',1511,20,.0005),('6y k=20 same, sd 10bp/day',1511,20,.001)):
        DR=np.zeros((R,T));x,m=port(R,T,k,drift=dr);x=x+DR;q,a=nwt(x,m)
        print(f'{lab:50s}',' | '.join(f"L{L}: {100*(abs(q[i])>1.96).mean():4.1f}/{100*(q[i]>1.645).mean():4.1f} sd {q[i].std():.2f}" for i,L in enumerate(LAGS)),f'| true SE of alpha {25200*a.std():.1f}%/y',flush=True)
    print('%.0f s'%(time.time()-t0))
