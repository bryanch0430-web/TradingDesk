"""Every strategy returns (panel, W, slots, lev). W[t] uses closes up to t only; the simulator trades at the open of t+1."""
import numpy as np, engine as e
from functools import lru_cache
T=e.T
MA10="SPY EFA EEM IWM VNQ TLT IEF GLD DBC LQD".split();MA8="SPY EFA EEM IWM VNQ TLT IEF GLD".split()
CTY="EWA EWC EWD EWG EWH EWI EWJ EWK EWL EWM EWN EWO EWP EWQ EWS EWT EWU EWW EWY EWZ EZA FXI".split();SEC="XLB XLE XLF XLI XLK XLP XLU XLV XLY".split()
@lru_cache(None)
def P_(k):return e.panel(k)
def pan(l):return P_(tuple(l))
def blank(P):return np.full(P['C'].shape,np.nan)
def monthly(P,score,k,absf,per,minn=None):
    W=blank(P)
    for t in np.nonzero(per)[0]:
        s=score[t].copy();s[np.isnan(P['C'][t])]=np.nan
        if (~np.isnan(s)).sum()<(minn or k):continue
        W[t]=0;o=np.argsort(-np.where(np.isnan(s),-9e9,s))[:k]
        for j in o:
            if not np.isnan(s[j]) and (not absf or s[j]>0):W[t,j]=1/k
    return W
def tsmom(n):
    P=pan(MA10);r=e.rets(P,n);W=blank(P)
    for t in np.nonzero(e.MEND)[0]:
        if (~np.isnan(r[t])).sum()>=5:W[t]=np.where(np.nan_to_num(r[t])>0,1/10,0)
    return P,W,10,None
def dual(n,k):P=pan(MA8);return P,monthly(P,e.rets(P,n),k,True,e.MEND,5),k,None
def trend(n):
    P=pan(['SPY']);m=e.roll(P['TR'],n,np.mean);W=blank(P);i=e.MEND&~np.isnan(m[:,0]);W[i,0]=(P['TR'][i,0]>m[i,0]);return P,W,1,None
def cmom(n):
    P=pan(CTY);s=np.full(P['TR'].shape,np.nan);s[n:]=P['TR'][n-21:-21]/P['TR'][:-n]-1;return P,monthly(P,s,3,False,e.MEND,15),3,None
def crev(n):P=pan(CTY);return P,monthly(P,-e.rets(P,n),3,False,e.WEND,15),3,None
def smom(n):P=pan(SEC);return P,monthly(P,e.rets(P,n),3,False,e.MEND,9),3,None
def slots(P,entry,rank,exit_,k,maxd):
    W=blank(P);held={}
    for t in range(1,T):
        ch=False
        for j in list(held):
            if exit_[t,j] or t-held[j]>=maxd:del held[j];ch=True
        if len(held)<k:
            for j in np.argsort(np.where(np.isnan(rank[t]),9e9,rank[t])):
                if len(held)>=k:break
                if entry[t,j] and j not in held:held[j]=t;ch=True
        if ch:
            W[t]=0
            for j in held:W[t,j]=1/k
    return W
def ibsf(P):
    with np.errstate(all='ignore'):return np.where(P['H']>P['L'],(P['C']-P['L'])/(P['H']-P['L']),np.nan)
def ibs(th):P=pan(CTY);b=ibsf(P);return P,slots(P,b<th,b,b>.8,3,5),3,None
def rsi(P,n):
    C=P['C'];d=np.diff(C,axis=0,prepend=C[:1]*np.nan);u=np.nan_to_num(np.maximum(d,0));v=np.nan_to_num(np.maximum(-d,0));a=np.zeros_like(C);b=np.zeros_like(C)
    for i in range(1,T):a[i]=(a[i-1]*(n-1)+u[i])/n;b[i]=(b[i-1]*(n-1)+v[i])/n
    with np.errstate(all='ignore'):return 100*a/(a+b)
def rsi2(th):
    P=pan("SPY DIA MDY IWM".split());C=P['C'];r=rsi(P,2);en=(C>e.roll(C,200,np.mean))&(r<th);return P,slots(P,en,r,C>e.roll(C,5,np.mean),2,10),2,None
# sessions to month end, from the exchange calendar (known in advance)
_n=np.zeros(T,int);_p=np.zeros(T,int)
for i in range(T-2,-1,-1):_n[i]=_n[i+1]+1 if e.MON[i]==e.MON[i+1] else 0
for i in range(1,T):_p[i]=_p[i-1]+1 if e.MON[i]==e.MON[i-1] else 0
def tom(k):
    P=pan(['SPY']);W=blank(P);W[_n==1,0]=1   # decided at the close of the second-to-last session, bought at the open of the last
    W[_p==k-1,0]=0;return P,W,1,None         # sold at the open after session k of the new month
def vrp(th):
    P=pan(['SVXY']);v=pan(['^VIX','^VIX3M'])['C'];W=blank(P);s=v[:,0]<th*v[:,1];ok=~np.isnan(v).any(1);last=None
    for t in np.nonzero(ok&~np.isnan(P['C'][:,0]))[0]:
        if last is None or s[t]!=last:W[t,0]=float(s[t]);last=s[t]
    lev=np.where(e.D<'2018-02-28',.5,1.)[:,None];return P,W,1,lev
def volm(tg):
    P=pan(['SPY']);v=e.roll(P['r'],20,np.std)[:,0]*252**.5;W=blank(P);i=e.WEND&(v>0);W[i,0]=np.minimum(1,tg/v[i]);return P,W,1,None
def rebal(k):
    P=pan(['SPY','TLT']);W=blank(P);TR=P['TR']
    for t in np.nonzero(_n==k)[0]:
        q=t-_p[t]-1
        if q<0 or np.isnan(TR[q]).any():continue
        x=TR[t]/TR[q]-1;W[t]=0;W[t,int(x[1]<x[0])]=1
        z=t+_n[t];W[z]=0
    return P,W,1,None
R1={'E02':('多資產時序動能',tsmom,[(252,),(126,),(189,)]),'E03':('雙動能 top1',dual,[(252,1),(126,1),(189,1),(252,2)]),'E04':('SPY 200日線',trend,[(200,),(150,),(250,)]),
'E05':('國家動能 12-1',cmom,[(252,),(126,),(189,)]),'E06':('國家週反轉',crev,[(5,),(3,),(10,)]),'E07':('行業動能',smom,[(126,),(189,),(252,)]),'E08':('國家 IBS',ibs,[(.2,),(.1,),(.3,)]),
'E09':('RSI2 指數',rsi2,[(10,),(5,),(15,)]),'E10':('月底效應',tom,[(3,),(2,),(4,)]),'E11':('VIX 期限結構 SVXY',vrp,[(1.,),(.95,),(1.05,)]),'E12':('波動率管理 SPY',volm,[(.10,),(.08,),(.12,)]),'E13':('月底股債再平衡',rebal,[(4,),(3,),(6,)])}
# ---- round 2
IND=SEC+"SMH XBI IBB KRE KBE XHB XRT XME XOP OIH ITA IYT IYR ITB KIE GDX".split()
def rp(n,tr=None):
    P=pan("SPY TLT GLD".split());v=e.roll(P['r'],n,np.std);W=blank(P);m=e.roll(P['TR'],tr,np.mean) if tr else None
    for t in np.nonzero(e.MEND&~np.isnan(v).any(1))[0]:
        w=1/v[t];w=w/w.sum()
        if tr:
            if np.isnan(m[t]).any():continue
            w=np.where(P['TR'][t]>m[t],w,0)
        W[t]=w
    return P,W,3,None
def lowv(n):P=pan(SEC);return P,monthly(P,-e.roll(P['r'],n,np.std),3,False,e.MEND,9),3,None
def imom(n):P=pan(IND);return P,monthly(P,e.rets(P,n),3,False,e.MEND,9),3,None
def seas(my):
    P=pan(CTY);ends=np.nonzero(e.MEND)[0];C=P['TR'];M=np.full((len(ends),len(CTY)),np.nan);M[1:]=C[ends[1:]]/C[ends[:-1]]-1;s=np.full(C.shape,np.nan)
    for i,t in enumerate(ends):
        q=[i+1-12*y for y in range(1,11) if i+1-12*y>0]
        if len(q)>=my:
            x=M[q];s[t]=np.where((~np.isnan(x)).sum(0)>=my,np.nanmean(np.where(np.isnan(x).all(0),0,x),0),np.nan)
    return P,monthly(P,s,3,False,e.MEND,10),3,None
def ltr(y):P=pan(CTY);return P,monthly(P,-e.rets(P,252*y),3,False,e.MEND,15),3,None
def credit(n):
    P=pan(['SPY']);q=pan(['HYG','IEF'])['TR'];x=(q[:,0]/q[:,1])[:,None];m=e.roll(x,n,np.mean)[:,0];W=blank(P);last=None
    for t in np.nonzero(e.WEND&~np.isnan(m))[0]:
        s=float(x[t,0]>m[t])
        if s!=last:W[t,0]=s;last=s
    return P,W,1,None
def trendsafe(n):
    P=pan("SPY TLT GLD".split());m=e.roll(P['TR'],n,np.mean)[:,0];r=e.rets(P,126);W=blank(P)
    for t in np.nonzero(e.MEND&~np.isnan(m)&~np.isnan(r[:,1:]).any(1))[0]:
        W[t]=0
        if P['TR'][t,0]>m[t]:W[t,0]=1
        else:
            j=1+int(np.argmax(r[t,1:]))
            if r[t,j]>0:W[t,j]=1
    return P,W,1,None
R2={'F01':('風險平價',rp,[(60,),(20,),(120,)]),'F02':('風險平價+趨勢',rp,[(60,200),(60,150),(60,250)]),'F03':('低波幅行業',lowv,[(252,),(126,),(63,)]),'F04':('產業 1 月動能',imom,[(21,),(42,),(63,)]),
'F05':('國家季節性',seas,[(5,),(3,),(8,)]),'F06':('國家長期反轉',ltr,[(5,),(3,),(4,)]),'F07':('信用訊號 SPY',credit,[(50,),(20,),(100,)]),'F08':('趨勢+避險資產',trendsafe,[(200,),(150,),(250,)])}
# ---- round 3
def uslead(k,mo):
    P=pan(CTY);u=e.rets(pan(['SPY']),21*mo)[:,0];r=e.rets(P,21*mo);W=monthly(P,-r,k,False,e.MEND,15);off=~np.isnan(W).all(1)&~(u>0);W[off]=0;return P,W,k,None
def gem(n):
    P=pan("SPY EFA AGG".split());r=e.rets(P,n);W=blank(P)
    for t in np.nonzero(e.MEND&~np.isnan(r[:,:2]).any(1)&~np.isnan(P['C'][:,2]))[0]:W[t]=0;W[t,(0 if r[t,0]>=r[t,1] else 1) if r[t,0]>0 else 2]=1
    return P,W,1,None
def hallo(a,z):
    P=pan(['SPY','IEF']);W=blank(P)
    for t in np.nonzero(e.MEND&~np.isnan(P['C']).any(1))[0]:
        n=e.MON[t]%12+1;W[t]=0;W[t,0 if n>=a or n<=z else 1]=1
    return P,W,1,None
def slope(y):
    P=pan(['TLT']);q=pan(['^TNX','^IRX'])['C'];x=q[:,0]-q[:,1]
    for t in range(1,T):
        if np.isnan(x[t]):x[t]=x[t-1]
    W=blank(P)
    for t in np.nonzero(e.MEND&~np.isnan(P['C'][:,0]))[0]:
        if t>=252*y:W[t,0]=float(x[t]>np.nanmedian(x[t-252*y+1:t+1]))
    return P,W,1,None
R3={'G01':('美國領先國家',uslead,[(3,1),(5,1),(3,2)]),'G02':('GEM',gem,[(252,),(126,),(189,)]),'G03':('冬季 SPY',hallo,[(11,4),(10,4),(11,5)]),'G04':('利差 TLT',slope,[(5,),(3,),(7,)])}
