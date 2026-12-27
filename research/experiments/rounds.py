import csv,json,sys,numpy as np,engine as e,strategies as s
from concurrent.futures import ProcessPoolExecutor
def first(W):
    i=np.nonzero(~np.isnan(W).all(1))[0];return i[0]+1
def one(a):
    k,p,main=a;nm,f,_={**s.R1,**s.R2,**s.R3}[k];P,W,sl,lev=f(*p);st=first(W);out=[]
    V=[('fixed',1,0)]+([('tiered',1,0),('fixed',2,0),('fixed',1,1)] if main else [])
    for plan,m,dl in V:
        r=e.sim(P,W,1280*sl,plan,m,dl,lev)
        for g in('DISC','VAL'):out.append((k,nm,p,plan,m,dl,g,e.stats(r,e.seg(g,st))))
    return out
if __name__=='__main__':
    rn=sys.argv[1] if len(sys.argv)>1 else '1'
    J=[(k,p,i==0) for k,v in getattr(s,'R'+rn).items() for i,p in enumerate(v[2])]
    with ProcessPoolExecutor(4) as ex:R=[x for r in ex.map(one,J) for x in r]
    json.dump(R,open(e.ROOT/f'research/results/round{rn}.json','w'),default=float,ensure_ascii=False)
    for k,nm,p,plan,m,dl,g,z in R:print(f"{k} {str(p):10s} {plan[:3]}x{m}{' d1' if dl else '   '} {g:4s} {e.fmt(z)}  {nm if g=='DISC' else ''}")
    b=dict(net=e.SPY,gross=e.SPY,turn=e.SPY*0,trades=[],exp=e.SPY*0+1)
    for g in('DISC','VAL'):
        z=e.stats(b,e.seg(g));print('SPY 買入持有',g,f"CAGR {z['cagr']:.2f} Sharpe {z['sharpe']:.2f} PF {z['pf']:.2f} DD {z['dd']:.0f}")
