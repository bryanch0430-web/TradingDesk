"""(1) rounds 1-3 rerun on 2020-cut data vs the stored JSON; (2) own share-count simulator vs engine.sim; (3) band 0; (4) idle cash earns the T-bill rate."""
from env import *
import json,rounds,strategies as s,time
from concurrent.futures import ProcessPoolExecutor
RR={**s.R1,**s.R2,**s.R3}
def mine(P,Wt,cap,fee=1.):
    "shares and dollars; written from RESEARCH_PLAN text plus the 5%-of-equity band"
    O,C,DV=P['O'],P['C'],P['DV'];T,N=O.shape;hs=np.array([e.half(x) for x in P['syms']]);sh=np.zeros(N);cash=float(cap);eq=np.full(T,float(cap));last=np.zeros(N);rt=np.zeros(T)
    for t in range(1,T):
        ok=~np.isnan(O[t]);px=np.where(ok,O[t],last)
        m=ok&(sh>0)&(DV[t]>0);sh=np.where(m,sh*(1+.7*DV[t]/np.where(ok,O[t],1)),sh)
        w=Wt[t-1]
        if not np.isnan(w).all():
            E=cash+(sh*px).sum();tg=np.nan_to_num(w)*E
            for j in range(N):
                cur=sh[j]*px[j];d=tg[j]-cur
                if not ok[j] or abs(d)<1e-9*E:continue
                if tg[j]>0 and cur>0 and abs(d)<.05*E:continue
                size=abs(d)/E*cap;c=(min(fee,.01*size)+hs[j]*size)*E/cap   # dollar cost at the plan size, scaled to present equity
                sh[j]+=d/px[j];cash-=d+c
        last=np.where(ok,C[t],last);eq[t]=cash+(sh*last).sum()
    r=np.zeros(T);r[1:]=eq[1:]/eq[:-1]-1;return r
def job(a):
    k,p,main=a;out=rounds.one(a);P,Wt,sl,lev=RR[k][1](*p);st=rounds.first(Wt);r=e.sim(P,Wt,1280*sl,lev=lev);x={}
    if lev is None and main:x['own']=float(np.abs(mine(P,Wt,1280*sl)-r['net']).max())
    b0=e.sim(P,Wt,1280*sl,lev=lev,band=0);cash=np.r_[0,1-r['exp'][:-1]];bill=dict(r,net=r['net']+np.maximum(cash,0)*e.RF)
    zero=e.sim(P,Wt,1280*sl,lev=lev,mult=0)
    for g in('DISC','VAL'):
        m=e.seg(g,st)
        for lab,q in(('band0',b0),('bill',bill),('free',zero)):
            z=e.stats(q,m);x[lab,g]=(z['t'],z['cagr'],z['sharpe'])
    x['maxexp']=float(r['exp'].max())
    n_=np.array([z[1]-z[0] for z in r['trades']]);return out,(k,p),x
if __name__=='__main__':
    t0=time.time();J=[(k,p,i==0) for k,v in RR.items() for i,p in enumerate(v[2])]
    with ProcessPoolExecutor(6) as ex:Q=list(ex.map(job,J))
    old=[x for i in(1,2,3) for x in json.load(open(W/f'research/results/round{i}.json',encoding='utf8'))]
    key=lambda x:(x[0],tuple(x[2]),x[3],x[4],x[5],x[6]);A={key(x):x[7] for x in old};B={key(x):x[7] for o,_,_ in Q for x in o}
    daily=[f for f in next(iter(A.values())) if f not in('ntr','tr','win')]
    print('rows',len(A),len(B),set(A)==set(B),'| largest gap over all daily statistics %.1e'%max(abs(A[k][f]-B[k][f]) for k in A for f in daily if A[k][f]==A[k][f]))
    val=[k for k in A if k[5]=='VAL'];ch=[k for k in val if A[k]['ntr']!=B[k]['ntr']];print('VAL rows with a different closed-trade count:',len(ch),'of',len(val),'| DISC rows:',sum(A[k]['ntr']!=B[k]['ntr'] for k in A if k[5]=='DISC'))
    mk=[(k,p) for k,p,m in J if m];mm=[(k,tuple(p),'fixed',1,0,'VAL') for k,p in mk];print('main settings: stored VAL trades',sum(A[k]['ntr'] for k in mm),'closed after 2020:',sum(A[k]['ntr']-B[k]['ntr'] for k in mm),'in',sum(A[k]['ntr']!=B[k]['ntr'] for k in mm),'of',len(mm))
    print('own simulator vs engine, main settings: n',sum('own' in x for _,_,x in Q),'max daily gap %.1e'%max(x['own'] for _,_,x in Q if 'own' in x))
    print('largest exposure',max((x['maxexp'],k) for _,k,x in Q))
    gate=lambda d,v:(d[0]>=2 and d[1]>0,v[0]>=1 and v[1]>0 and v[2]>=.6)
    for lab in('base','band0','bill','free'):
        res={}
        for _,k,x in Q:
            if lab=='base':z=[B[(k[0],tuple(k[1]),'fixed',1,0,g)] for g in('DISC','VAL')];d,v=[(q['t'],q['cagr'],q['sharpe']) for q in z]
            else:d,v=x[lab,'DISC'],x[lab,'VAL']
            res[k]=gate(d,v)
        both=[k for k in res if all(res[k])]
        if lab=='base':base=res
        print(f"{lab:6s} pass DISC {sum(r[0] for r in res.values())} pass VAL {sum(r[1] for r in res.values())} both {both}\n       changed gates vs base:",[(k,base[k],res[k]) for k in res if res[k]!=base[k]])
    z={k:x for _,k,x in Q};print('E02 main DISC t: engine %.2f, band 0 %.2f'%(B[('E02',(252,),'fixed',1,0,'DISC')]['t'],z[('E02',(252,))]['band0','DISC'][0]));print('seconds %.0f'%(time.time()-t0))
