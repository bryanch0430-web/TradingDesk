"""Equal-weight benchmark: the code's version, a like-for-like version, and the published index/ETF."""
import json, sys
from common import *
import replica as R, entity as N
Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M'].copy(); A=Z['A']; C=A[...,3]; O=A[...,0]; DV=np.nan_to_num(A[...,5])
ident=json.loads((OUT/'ident.json').read_text()) if (OUT/'ident.json').exists() else {'wrong':{}}
L=json.load(open(OUT/'rows.json'))
pc=np.vstack([np.full((1,len(S)),np.nan),C[:-1]])
def ret(w,DVx=DV): return (C+w*DVx)/pc-1
def daily(r,M):
    Ml=np.vstack([np.zeros((1,len(S)),bool),M[:-1]]); x=np.where(Ml&~np.isnan(r),r,np.nan)
    with np.errstate(all='ignore'): return np.nan_to_num(np.nanmean(x,1))
def third_friday(i):
    d=dt.date.fromisoformat(D[i]); return d.month in (3,6,9,12) and d.weekday()==4 and 15<=d.day<=21
def quarterly(r,M):
    """equal weights set at the close of the third Friday of Mar/Jun/Sep/Dec; leavers sold at last member close, joiners wait for the next rebalance."""
    Ml=np.vstack([np.zeros((1,len(S)),bool),M[:-1]]); w=None; o=np.zeros(T); x=np.nan_to_num(r); s0=np.nonzero(D>='2000-01-01')[0][0]
    # third Friday can be a holiday: rebalance on the last session on or before it
    reb=np.zeros(T,bool); reb[s0]=True
    for y in range(2000,2021):
        for q in (3,6,9,12):
            f=dt.date(y,q,15); f+=dt.timedelta(days=(4-f.weekday())%7); k=np.nonzero(D<=f.isoformat())[0][-1]; reb[k]=True
    for t in range(s0,T):
        if w is not None:
            a=w*Ml[t]*~np.isnan(r[t]); a=a/a.sum(); o[t]=(a*x[t]).sum(); w=a*(1+x[t]); w/=w.sum()
        if reb[t]: k=M[t]&~np.isnan(C[t]); w=k/k.sum()
    return o
Mc=M.copy()
for k,v in ident.get('harm',{}).items():   # member spans that belong to a company that was not in the index
    for a0,b0 in v: Mc[(D>=a0)&(D<b0),S.index(k)]=False
def repaired():
    global S,C,DV,pc
    z=np.load(OUT/'fixM.npz'); S2=[str(x) for x in z['S']]; A2=np.full((T,len(S2),2),np.nan)
    for j,k in enumerate(S2):
        for i,b in R.px(k).items(): A2[i,j]=(b[3],b[5])
    S=S2; C=A2[...,0]; DV=np.nan_to_num(A2[...,1]); pc=np.vstack([np.full((1,len(S)),np.nan),C[:-1]]); m=z['M']; return daily((C+.7*DV)/pc-1,m),quarterly((C+DV)/pc-1,m)
RSP={2004:16.5,2005:7.4,2006:15.5,2007:.9,2008:-40.1,2009:44.6,2010:21.4,2011:-.7,2012:16.7,2013:35.5,2014:14.1,2015:-2.7,2016:14.5,2017:18.5,2018:-7.8,2019:28.9,2020:12.7}
FEE=lambda y:.40 if y<2018 else .20
def yr(o,y): return 100*(np.prod(1+o[YR==y])-1)
if __name__=='__main__':
    r1=ret(1.); r7=ret(.7); V=dict(code=daily(r7,M),daily_gross=daily(r1,M),daily_price=daily(ret(0.),M),qtr_gross=quarterly(r1,Mc),qtr_gross_dirty=quarterly(r1,M)); n0=[M[YR==y].sum(1).mean() for y in range(2000,2021)]; V['rep_code'],V['rep_qtr']=repaired()
    print('year names/day  code(70%div,daily)  daily gross  quarterly gross | RSP ETF +fee | gap qtr-index  gap code-index'); ga=[];gb=[]
    for y in range(2000,2021):
        i=RSP.get(y); i=(1+i/100)*(1+FEE(y)/100)*100-100 if i is not None else np.nan; q=yr(V['qtr_gross'],y); c=yr(V['code'],y); ga.append(q-i);gb.append(c-i)
        print(y,f"{n0[y-2000]:6.0f} {c:8.1f} {yr(V['daily_gross'],y):8.1f} {q:8.1f} {yr(V['qtr_gross_dirty'],y):8.1f} repaired {yr(V['rep_code'],y):6.1f} {yr(V['rep_qtr'],y):6.1f} | {i:7.1f} | {q-i:+6.1f} {c-i:+6.1f}")
    def cum(o,a,b): return np.prod([1+yr(o,y)/100 for y in range(a,b+1)])
    idx=lambda a,b:np.prod([(1+RSP[y]/100)*(1+FEE(y)/100) for y in range(a,b+1)])
    i03=1.651/idx(2004,2009); print('index 2000-03 cumulative implied by the FT 65.1%% decade figure: %.3f'%i03)
    for nm in V:
        z=[nm]
        for a,b,ix in ((2000,2003,i03),(2004,2009,idx(2004,2009)),(2010,2014,idx(2010,2014)),(2015,2020,idx(2015,2020)),(2000,2014,1.651*idx(2010,2014)),(2004,2020,idx(2004,2020)),(2000,2020,1.651*idx(2010,2020))):
            n=b-a+1; e=100*(cum(V[nm],a,b)**(1/n)-1); f=100*(ix**(1/n)-1); z.append(f'{a}-{b}: {e:.1f} vs {f:.1f} = {e-f:+.1f}')
        print(' | '.join(z))
    np.savez(OUT/'ew.npz',**V)
