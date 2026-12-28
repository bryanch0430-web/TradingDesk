"""Why B3 finds SE 5.7 and I find 4.3 at k=5: same method, three universes. Also stale opens on big-news days."""
from env import *
import json,math,random
def nwa(y,m):b=np.linalg.lstsq(np.column_stack([np.ones(len(y)),m]),y,rcond=None)[0];return b[0]
z=np.load(OUT/'panel.npz');A,M,S=z['A'],z['M'],list(z['S']);O,C,VO=A[...,0],A[...,3],A[...,4];DV=np.nan_to_num(A[...,5]);pc=np.vstack([np.full((1,C.shape[1]),np.nan),C[:-1]])
with np.errstate(all='ignore'):r=(C+.7*DV)/pc-1
k=np.nonzero(e.YEARFRAC>=2015)[0];R=np.nan_to_num(r[k]);has=~np.isnan(r[k]);Mk=M[k]&has
def run(elig,kk=5,n=600,seed=3):
    g=np.random.default_rng(seed);EW=(R*elig).sum(1)/elig.sum(1);al=[];lst=[np.nonzero(elig[t])[0] for t in range(len(k))]
    for _ in range(n):
        P=np.zeros(len(k))
        for s in range(kk):
            p=0;L=int(g.integers(1,51))
            while p<len(k):q=min(len(k),p+L);P[p:q]+=R[p:q,g.choice(lst[p])];p=q;L=50
        al.append(nwa(P/kk,EW)*252e2)
    sd=np.std(al);w=(R-EW[:,None])[elig];return sd,2.487*sd,2.487*sd*50/252,100*w.std()*252**.5
allp=has.copy()
for lab,el in(('members on the entry date (what PEAD would trade)',Mk),('every downloaded name with a price, member or not',allp)):
    for kk in(5,20):print(f'{lab}, k={kk}: SE %.1f, detectable edge %.0f%%/yr = %.1f%% per 50-day trade; idiosyncratic vol %.0f%%'%run(el,kk))
print('--- share of days on which open == previous close to the cent')
x=(C/pc-1);v=np.full(VO.shape,np.nan);cs=np.cumsum(np.nan_to_num(VO),0);v[51:]=(cs[50:-1]-cs[:-51])/50;Ml=M&~np.isnan(pc)
ev=Ml&(np.abs(x)>=.05)&(VO>=2.5*v);nxt=np.vstack([np.zeros((1,ev.shape[1]),bool),ev[:-1]])&Ml;Y=e.YEARFRAC[:,None]
for a,b in((2000,2000),(2001,2001),(2002,2002),(2003,2003),(2004,2004),(2005,2005),(2006,2007),(2008,2010),(2011,2014),(2015,2020)):
    w=(Y>=a)&(Y<=b);eq=np.abs(O/pc-1)<1e-6;h=lambda q:'%5.1f%% (n %6d)'%(100*eq[q&w].mean(),(q&w).sum());print(a,b,'all',h(Ml),'| big-move day (>=5% on 2.5x volume)',h(ev),'| day after = the fill day',h(nxt))
ex=[(S[j],e.DAYS[t],round(100*x[t,j],1)) for t,j in np.argwhere(ev&(np.abs(O/pc-1)<1e-6)&(Y==2002))];print('examples 2002, big-move days with open = previous close:',len(ex),ex[:8])
