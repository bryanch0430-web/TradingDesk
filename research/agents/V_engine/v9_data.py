"""Own recomputation of B2's data findings on my panel: extreme moves, splits, spin-off days, momentum ranks, penny check, drop-outs, equal-weight average, open-price quality."""
from env import *
import csv,json,pickle,datetime as dt
from collections import Counter
rows,used,lost,_=pickle.load(open(OUT/'rows.pkl','rb'));z=np.load(OUT/'panel.npz');A,M,S=z['A'],z['M'],list(z['S']);O,H,Lo,C,V=[A[...,i] for i in range(5)];DV=np.nan_to_num(A[...,5]);T,N=C.shape;Y=e.YEARFRAC
pc=np.vstack([np.full((1,N),np.nan),C[:-1]])
with np.errstate(all='ignore'):r=(C+.7*DV)/pc-1;pr=C/pc-1;full=(C+DV)/pc-1
rm=np.where(M,r,np.nan);pm=np.where(M,pr,np.nan)
print('stocks.py:52 definition, |r|>45% on member days through 2020:',int((np.abs(rm)>.45).sum()),dict(Counter(Y[np.argwhere(np.abs(rm)>.45)[:,0]].tolist())))
print('price move only, |C/pC-1|>45%:',int((np.abs(pm)>.45).sum()),'>25% by year',{y:int((np.abs(pm[Y==y])>.25).sum()) for y in(2000,2002,2008,2009,2020)})
inter=0
for j in range(N):
    k=np.nonzero(~np.isnan(C[:,j]))[0];inter+=(k[-1]-k[0]+1)-len(k)
print('missing bars inside a series',inter,'| H/L inconsistent',int(((H<np.fmax(O,C)*.9999)|(Lo>np.fmin(O,C)*1.0001)).sum()),'| last bar before the end',sum(np.isnan(C[-1])))
def raw(s):return json.loads((W/f'data/research/sp/raw/{s}.json').read_text())['chart']['result'][0]
sp=[];big=0;n=0;lv=[]
for j,s in enumerate(S):
    for v in raw(s)['events'].get('splits',{}).values():
        d=dt.datetime.fromtimestamp(v['date'],dt.timezone.utc).date().isoformat();q=v['numerator']/v['denominator']
        if d<'2000-01-01' or d not in e.IX:continue
        t=e.IX[d]
        if np.isnan(pc[t,j]):continue
        n+=1;g=O[t,j]/pc[t,j]
        if abs(np.log(q))>.25 and abs(np.log(g)+np.log(q))<.12:big+=1;sp.append((s,d,round(q,3),round(g,3)))
        if q>=1.5 and t>21 and t<T-20:
            a,b=V[t-20:t,j],V[t:t+20,j]
            if a.min()>0 and b.min()>0:lv.append(np.log(np.median(b)/np.median(a)))
print('split events 2000-2020',n,'| days that look unadjusted (open gap = 1/ratio within 12%)',big,sp,'| median log volume change at splits >=1.5',round(float(np.median(lv)),2),'n',len(lv))
print('--- spin-off days: code return | return with full dividend | split factor and dividend that day')
for s,d in(('DHR','2016-07-05'),('EXPE','2011-12-21'),('VTR','2015-08-18'),('MO','2008-03-31'),('ROK','2001-07-02'),('EFX','2001-07-09'),('JCI','2007-07-02'),('RIG','2007-11-27'),('XRX','2017-01-03'),('ETN','2001-01-02'),('DLX','2001-01-02'),('CNP','2002-10-01'),('ABT','2004-05-03'),('FIS','2008-07-02'),('MDLZ','2012-10-02'),('CAH','2009-09-01'),('MO','2007-04-02')):
    j=S.index(s) if s in S else None
    if j is None:print(s,'not in panel');continue
    t=e.IX.get(d);c=[t] if t else []
    ts=[k for k in range(max(1,(t or 0)-4),(t or 0)+5) if DV[k,j]>.03*pc[k,j]] or c
    for k in ts:
        spl=[round(v['numerator']/v['denominator'],4) for v in raw(s)['events'].get('splits',{}).values() if dt.datetime.fromtimestamp(v['date'],dt.timezone.utc).date().isoformat()==e.DAYS[k]]
        print(f"  {s} {e.DAYS[k]} member {bool(M[k,j])} code {100*r[k,j]:+.1f}% full div {100*full[k,j]:+.1f}% price only {100*pr[k,j]:+.1f}% split {spl} div {DV[k,j]:.3f} prev close {pc[k,j]:.3f}")
sus=[(S[j],e.DAYS[t],round(100*r[t,j],1)) for t,j in np.argwhere(M&(DV>.05*pc))];print('member days with a dividend above 5% of price:',len(sus))
# momentum ranks (selection only, no returns of the rule)
x=np.where(np.isnan(r),0,r);TR=np.cumprod(1+x,0);TR[np.isnan(C)]=np.nan;s_=np.full(C.shape,np.nan);s_[252:]=TR[231:-21]/TR[:-252]-1;s_=np.where(M&~np.isnan(C),s_,np.nan);me=[t for t in np.nonzero(e.MEND)[0] if (~np.isnan(s_[t])).sum()>=100]
top={t:[S[j] for j in np.argsort(-np.where(np.isnan(s_[t]),-9e9,s_[t]))[:5]] for t in me};mn=[e.DAYS[t] for t in me if 'MNST' in top[t] and '2003-05-01'<=e.DAYS[t]<'2008-11-10'];print('month-ends',len(me),'| MNST in momentum top 5 while standing for Monster Worldwide:',len(mn),mn[0],mn[-1],Counter(d[:4] for d in mn))
# whole-cent test
t=T-1;k=M[t];c=C[t,k];off=np.abs(c*100-np.round(c*100))>.02;print('members with prices on 2020-12-31',int(k.sum()),'| close not a whole cent',int(off.sum()));k5=M&(Y[:,None]==2020)&(np.arange(T)>=T-22)[:,None];print('  any December 2020 close not a whole cent:',int(((np.abs(C*100-np.round(C*100))>.02)&k5).any(0).sum()))
# drop-outs
L=[q for q in csv.DictReader(open(W/'data/research/agents/B2_universe/ext/sp500_changes.csv',encoding='utf8')) if q['action']=='remove' and '2000-01-01'<=q['date']<='2020-12-31'];lab={(q['ticker'],q['date']):q['reason'] for q in L}
Ml=np.vstack([np.zeros((1,N),bool),M[:-1]]);ew=np.nan_to_num(np.nanmean(np.where(Ml&~np.isnan(r),r,np.nan),1));EWi=np.cumprod(1+ew);res=[]
for q,s,ch,h,n_ in used:
    if lab.get((q[0],q[3]))=='market cap' and s!='CNC':
        t=int(np.searchsorted(e.D,q[3]))-1;j=S.index(s)
        if t>=252 and not np.isnan(C[t-252,j]):res.append((TR[t,j]/TR[t-252,j]-1)-(EWi[t]/EWi[t-252]-1))
print('size drop-outs with a full year: n',len(res),'mean relative return %.1f%% median %.1f%%'%(100*np.mean(res),100*np.median(res)))
# equal weight
def cg(x,m):return 100*(np.prod(1+x[m])**(252/m.sum())-1)
rf=np.where(Ml&~np.isnan(full),full,np.nan);daily_full=np.nan_to_num(np.nanmean(rf,1))
# quarterly rebalanced, all dividends, wrong-company spans out
bad=[('BIIB','2000-01-01','2003-11-13'),('CB','2000-01-01','2002-01-30'),('CB','2008-07-18','2010-07-15'),('CNC','2001-01-01','2002-07-25'),('IR','2017-01-01','2020-03-03'),('JCI','2009-03-17','2010-08-27'),('MNST','2003-05-01','2008-11-10'),('PLD','2003-07-17','2011-06-03')]
G=M.copy()
for s,a,b in bad:G[(e.D>=a)&(e.D<b),S.index(s)]=False
Gl=np.vstack([np.zeros((1,N),bool),G[:-1]]);h=np.zeros(N);qr=np.zeros(T)
for t in range(1,T):
    if Gl[t].sum()<50:continue
    new=e.MON[t]!=e.MON[t-1] and e.MON[t] in(1,4,7,10)
    if h.sum()==0 or new:h=np.where(Gl[t]&~np.isnan(full[t]),1.,0)
    else:h=np.where(Gl[t]&~np.isnan(full[t]),h,0)
    a=h.sum();h=h*(1+np.nan_to_num(full[t]));qr[t]=h.sum()/a-1
P_={'2000-14':(Y>=2000)&(Y<=2014),'2015-20':Y>=2015,'2000-03':(Y>=2000)&(Y<=2003),'2004-14':(Y>=2004)&(Y<=2014),'2004-20':Y>=2004}
yrs={y:(100*(np.prod(1+ew[Y==y])-1),100*(np.prod(1+qr[Y==y])-1)) for y in range(2000,2021)};json.dump(yrs,open(OUT/'ew_years.json','w'))
ann=lambda i,a,b:100*(np.prod([1+yrs[y][i]/100 for y in range(a,b+1)])**(1/(b-a+1))-1)
for a,b in((2000,2014),(2015,2020),(2000,2003),(2004,2014),(2004,2020)):print(f'equal weight {a}-{b}: code definition {ann(0,a,b):.1f}  like-for-like {ann(1,a,b):.1f}')
print('per year like-for-like',{y:round(v[1],1) for y,v in yrs.items()})
# open quality
print('--- open price: share of member days (with a real close move) where open equals previous close exactly, or equals the same day close exactly')
for a,b in((2000,2001),(2002,2004),(2005,2009),(2010,2014),(2015,2020)):
    k=Ml&(Y[:,None]>=a)&(Y[:,None]<=b)&~np.isnan(pc);print(a,b,'open=prev close %.2f%%  open=close %.2f%%  open=high=low=close %.3f%%  median |gap| %.2f%%'%(100*(np.abs(O-pc)<1e-6)[k].mean(),100*(np.abs(O-C)<1e-6)[k].mean(),100*((O==H)&(H==Lo)&(Lo==C))[k].mean(),100*np.nanmedian(np.abs(O/pc-1)[k])))
