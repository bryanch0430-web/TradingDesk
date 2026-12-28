import sys,json,csv,math,numpy as np,engine as e,stocks,strategies as s
from concurrent.futures import ProcessPoolExecutor
T=e.T;P=stocks.load();M,TR,C=P['M'],P['TR'],P['C'];nan=np.nan
def rl(x,n,fn):
    o=np.full(x.shape,nan)
    if fn=='mean' or fn=='std':
        z=np.nan_to_num(x);c=np.vstack([np.zeros((1,x.shape[1])),np.cumsum(z,0)]);k=np.vstack([np.zeros((1,x.shape[1])),np.cumsum(~np.isnan(x),0)]);ok=(k[n:]-k[:-n])==n;m=(c[n:]-c[:-n])/n
        if fn=='std':
            c2=np.vstack([np.zeros((1,x.shape[1])),np.cumsum(z*z,0)]);m=np.sqrt(np.maximum((c2[n:]-c2[:-n])/n-m*m,0))
        o[n-1:]=np.where(ok,m,nan)
    else:
        for i in range(n-1,T):o[i]=x[i-n+1:i+1].max(0)
    return o
def mon(score,k,per=None):
    W=np.full(C.shape,nan);sc=np.where(M&~np.isnan(C),score,nan)
    for t in np.nonzero(e.MEND if per is None else per)[0]:
        if (~np.isnan(sc[t])).sum()<100:continue
        W[t]=0;W[t,np.argsort(-np.where(np.isnan(sc[t]),-9e9,sc[t]))[:k]]=1/k
    return W
def skip(n):x=np.full(C.shape,nan);x[n:]=TR[n-21:-21]/TR[:-n]-1;return x
def ev(th,hold,k,sign):
    x=(P['r']-e.SPY[:,None])*sign;v=np.full(C.shape,nan);v[1:]=rl(P['V'],50,'mean')[:-1]
    en=M&(x>=th)&(P['V']>=2.5*v);return s.slots(dict(C=C),en,-x,np.zeros(C.shape,bool),k,hold)
def wrev(n,k):r=e.rets(P,n);return mon(np.where(TR>rl(TR,200,'mean'),-r,nan),k,e.WEND)
def seas(my,k):
    E=np.nonzero(e.MEND)[0];Q=np.full((len(E),C.shape[1]),nan);Q[1:]=TR[E[1:]]/TR[E[:-1]]-1;sc=np.full(C.shape,nan)
    for i,t in enumerate(E):
        q=[i+1-12*y for y in range(1,11) if i+1-12*y>0]
        if len(q)>=my:x=Q[q];n=(~np.isnan(x)).sum(0);sc[t]=np.where(n>=my,np.nansum(x,0)/np.maximum(n,1),nan)
    return mon(sc,k)
def rsi2(th,k):r=s.rsi(P,2);return s.slots(dict(C=C),M&(TR>rl(TR,200,'mean'))&(r<th),r,TR>rl(TR,5,'mean'),k,10)
R={'S01':('好消息延續',lambda k,th=.05,h=40:ev(th,h,k,1),[(),(.05,20),(.05,60),(.04,40),(.07,40)]),'S02':('壞消息反彈',lambda k,th=.08,h=20:ev(th,h,k,-1),[(),(.08,10),(.08,40),(.06,20),(.12,20)]),
'S03':('週反轉',lambda k,n=5:wrev(n,k),[(),(3,),(10,)]),'S04':('動能 12-1',lambda k,n=252:mon(skip(n),k),[(),(126,),(189,)]),'S05':('52 週高位',lambda k,n=252:mon(TR/rl(TR,n,'max'),k),[(),(126,)]),
'S06':('低波幅',lambda k,n=252:mon(-rl(P['r'],n,'std'),k),[(),(126,)]),'S07':('平穩動能',lambda k,n=252:mon(skip(n)/rl(P['r'],252,'std'),k),[(),(126,),(189,)]),'S08':('季節性',lambda k,y=5:seas(y,k),[(),(3,)]),'S09':('RSI2',lambda k,th=5:rsi2(th,k),[(),(2,),(10,)])}
Mlag=np.vstack([np.zeros((1,C.shape[1]),bool),M[:-1]]);_x=np.where(Mlag&~np.isnan(P['r']),P['r'],nan);EW=np.nan_to_num(np.nanmean(_x,1))
def ew(res,m,key='net'):
    x=res[key][m]-e.RF[m];a,t,b=e.alpha(x,EW[m]-e.RF[m]);return 100*a,t
def one(a):
    i,p,k,kw=a;W=R[i][1](k,*p);st=np.nonzero(~np.isnan(W).all(1))[0][0]+1;r=e.sim(P,W,1280*k,**kw);o=[]
    for g in('DISC','VAL'):
        m=e.seg(g,st);z=e.stats(r,m);z['ew'],z['ewt']=ew(r,m);z['ewg'],z['ewgt']=ew(r,m,'gross');o.append((i,R[i][0],p,k,kw,g,z))
    return o
if __name__=='__main__':
    J=[(i,p,5,{}) for i,v in R.items() for p in v[2]]+[(i,(),k,{}) for i in R for k in(1,2,10)]+[(i,(),5,kw) for i in R for kw in(dict(mult=2),dict(delay=1))]
    with ProcessPoolExecutor(3) as ex:Q=[x for r in ex.map(one,J) for x in r]
    json.dump(Q,open(e.ROOT/'research/results/round4.json','w'),default=float,ensure_ascii=False)
    for i,nm,p,k,kw,g,z in Q:print(f"{i} {str(p):11s}k{k:<2d}{'2x' if 'mult' in kw else 'd1' if kw else '  '} {g:4s} CAGR {z['cagr']:+6.1f} (毛 {z['gcagr']:+6.1f}) Sh {z['sharpe']:+.2f} PF {z['pf']:.2f} DD {z['dd']:4.0f} | aSPY {z['alpha']:+6.1f} t{z['t']:+.1f} | aEW {z['ew']:+6.1f} t{z['ewt']:+.1f} (毛 t{z['ewgt']:+.1f}) | turn {z['turn']:4.0f} n{z['ntr']} avg {z['tr']:+.2f}% win {z['win']:.0f}%")
    for g in('DISC','VAL'):
        m=e.seg(g)&(e.D>='2000-02-01');x=EW[m];print('EW 股票池',g,f"CAGR {100*(np.prod(1+x)**(252/m.sum())-1):.1f}  SPY {100*(np.prod(1+e.SPY[m])**(252/m.sum())-1):.1f}")
