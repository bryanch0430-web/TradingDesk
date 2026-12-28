"""Rerun the main settings of rounds 1-3 on data that stops at 2020-12-31 and compare with the stored results (which were computed on data to 2026-12-24).
Any change in the VAL trade count is a trade entered before and closed after 2020-12-31. ETFs only."""
import _env,json,sys,time,numpy as np,strategies as s
e=_env.e;t0=time.time();R=_env.W+'/research/results/';ref={}
for i in(1,2,3):
    for x in json.load(open(R+f'round{i}.json',encoding='utf-8')):ref[(x[0],tuple(x[2]),x[3],x[4],x[5],x[6])]=x[7]
out=[];rows=[]
for k,v in {**s.R1,**s.R2,**s.R3}.items():
    p=v[2][0];P,W,sl,lev=v[1](*p);st=np.nonzero(~np.isnan(W).all(1))[0][0]+1;r=e.sim(P,W,1280*sl,'fixed',1,0,lev);np.savez_compressed(_env.W+f'/data/research/agents/B3_stats/net_{k}.npz',net=r['net'],st=st)
    for g in('DISC','VAL'):
        m=e.seg(g,st);z=e.stats(r,m);q=ref[(k,tuple(p),'fixed',1,0,g)];idx=np.nonzero(m)[0]
        tr=[x for x in r['trades'] if idx[0]<=x[0]<=idx[-1]];ins=[x[3] for x in tr if x[1]<=idx[-1]]
        dmax=max(abs(z[c]-q[c]) for c in('cagr','sharpe','alpha','t','dd'));worst=max(('cagr','sharpe','alpha','t','dd'),key=lambda c:abs(z[c]-q[c]))
        if g=='DISC':a=f"DISC maxdiff {dmax:.3f}({worst}) n {q['ntr']}/{z['ntr']} crossers {len(tr)-len(ins)} avg {z['tr']:+.2f}% -> {100*np.mean(ins) if ins else float('nan'):+.2f}% without"
        else:print(f"{k} {a} | VAL maxdiff {dmax:.3f}({worst}) n stored {q['ntr']} vs truncated {z['ntr']} -> closed in 2021+ {q['ntr']-z['ntr']}",flush=True);rows.append((k,q['ntr'],q['ntr']-z['ntr']))
print('strategies with at least one VAL trade closed in 2021+:',sum(x[2]>0 for x in rows),'of',len(rows),'| trades',sum(x[2] for x in rows),'of',sum(x[1] for x in rows),'| %.0f s'%(time.time()-t0))
