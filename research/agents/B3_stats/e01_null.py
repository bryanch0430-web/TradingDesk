"""E01 validation segment: (1) how many alerts sit in the last 20 sessions of 2020, so that their forward return needs 2021 prices;
(2) real size of the E01 test: alerts keep their true pattern but are shifted in time against returns (circular shift), which removes any real link. ETFs, data to 2020-12-31."""
import _env,time,json,numpy as np,datetime as dt,warnings;warnings.filterwarnings('ignore')
from decimal import Decimal
from concurrent.futures import ProcessPoolExecutor
import e01_signals as g
e=_env.e;i0=e.IX['2015-01-02']
def one(s):
    b=e.load(s);d=[x for x in sorted(b) if x>='2014-01-02'];q=Decimal('0.0001');B=[g.Bar(dt.date.fromisoformat(x),*[Decimal(v).quantize(q) for v in b[x][:4]],Decimal(int(b[x][4]))) for x in d];o=[]
    for i,x in enumerate(d):
        if x<'2015-01-01' or i<205:continue
        a=g.K['analyze'](B[i-205:i+1]);o+=[(e.IX[x]-i0,k) for z in (a['alerts'] if a else []) for k in (z['code'],z['bias'])]
    return s,o
if __name__=='__main__':
    t0=time.time();from mc_e01 import test
    with ProcessPoolExecutor(6) as ex:R=dict(ex.map(one,g.LEV+g.NEW,chunksize=2))
    n=e.T-i0;print('signals %.0f s'%(time.time()-t0));ref={(o[0],o[2],o[3]):o for o in json.load(open(_env.W+'/research/results/e01.json',encoding='utf-8')) if o[1]=='VAL'};rng=np.random.default_rng(1)
    for lab,G in(('LEV',g.LEV),('NEW',g.NEW)):
        P=e.panel(G);C=P['TR'];A={}
        for j,s in enumerate(G):
            for t,k in R[s]:A.setdefault(k,np.zeros((n,len(G)),bool))[t,j]=True
        late=sum(A[k][-20:].sum() for k in('BULL','BEAR'));tot=sum(A[k].sum() for k in('BULL','BEAR'));print(lab,'BULL+BEAR fund-days',tot,'(stored',ref[(lab,'BULL',1)][4]+ref[(lab,'BEAR',1)][4],') in the last 20 sessions of 2020:',late)
        win=np.ones(n,bool)
        for h in(1,5,20):
            x=np.full(C.shape,np.nan);x[:e.T-h]=(1+P['id'][1:e.T-h+1])*(C[h:]/C[1:e.T-h+1])-1;x=x[i0:];q={}
            for k in A:
                if A[k].sum()<100 or k=='NEUTRAL':continue
                q[k]=np.array([test(x,np.roll(A[k],int(z),0),h,win)[3] for z in rng.integers(60,n-60,60)])
            sd={k:v.std() for k,v in q.items()};c=[v for k,v in sd.items() if k not in('BULL','BEAR')];print(f"  {lab} h={h:2d}: sd of t under no link (should be 1): BULL {sd['BULL']:.2f} BEAR {sd['BEAR']:.2f}, single codes median {np.median(c):.2f} range {min(c):.2f}-{max(c):.2f}, |t|>1.96 in {100*np.mean([np.abs(v)>1.96 for k,v in q.items() if k not in('BULL','BEAR')]):.1f}%",flush=True)
    print('%.0f s'%(time.time()-t0))
