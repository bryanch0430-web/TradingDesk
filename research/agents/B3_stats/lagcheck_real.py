"""t-statistics of the main settings of rounds 1-3 (ETFs, data to 2020-12-31) at several lags, and a paired circular block bootstrap. Uses net series saved by replicate.py."""
import _env,numpy as np,strategies as s,math
from statistics import NormalDist
e=_env.e;ND=NormalDist();rng=np.random.default_rng(5);LAGS=(0,10,21,63,126)
def boot(x,m,B=2000,b=63):
    n=len(x);k=math.ceil(n/b);Z=np.column_stack([x,m,x*m,m*m]);c=np.vstack([np.zeros((1,4)),np.cumsum(np.vstack([Z,Z[:b]]),0)]);i=rng.integers(0,n,(B,k));S=(c[i+b]-c[i]).sum(1)/(k*b)
    f=lambda S:(S[...,0]-S[...,1]*(S[...,2]-S[...,0]*S[...,1])/(S[...,3]-S[...,1]**2))*252
    a=f(Z.mean(0));A=f(S);return a,np.mean(A-a>=a),A.std()
if __name__=='__main__':
    P=[];print('id  seg  alpha%/y | t at lag 0 10 21 63 126 | one-sided p: NW10 normal, block bootstrap 63d')
    for k in {**s.R1,**s.R2,**s.R3}:
        z=np.load(_env.W+f'/data/research/agents/B3_stats/net_{k}.npz')
        for g in('DISC','VAL'):
            m=e.seg(g,int(z['st']));x=z['net'][m]-e.RF[m];b=e.SPY[m]-e.RF[m];t=[e.alpha(x,b,L)[1] for L in LAGS];a,p,sd=boot(x,b);P.append([k,g]+t)
            print(f"{k} {g:4s} {100*a:+6.2f} | "+' '.join(f'{v:+.2f}' for v in t)+f" | {1-ND.cdf(t[1]):.3f} {p:.3f}"+('  <- decision changes at lag 63' if (t[1]>=(2 if g=='DISC' else 1))!=(t[3]>=(2 if g=='DISC' else 1)) else ''))
    Q=np.array([p[2:] for p in P],float);r=np.abs(Q)/np.abs(Q[:,[1]]);print('median |t(L)|/|t(10)| at lag 0,10,21,63,126:',np.round(np.median(r,0),2),'| range at 63:',np.round([r[:,3].min(),r[:,3].max()],2))
