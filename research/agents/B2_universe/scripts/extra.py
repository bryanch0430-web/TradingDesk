"""Exits, delisting, drop-out returns, distribution-day errors, printed extreme moves, cent-grid check."""
import json
from collections import Counter, defaultdict
from common import *
import entity as N, replica as R
Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M']; A=Z['A']; C=A[...,3]; V=A[...,4]; DV=np.nan_to_num(A[...,5]); L=json.load(open(OUT/'rows.json')); V0=np.load(OUT/'ew.npz')
pc=np.vstack([np.full((1,len(S)),np.nan),C[:-1]]); rc=(C+.7*DV)/pc-1; rg=(C+DV)/pc-1
print('--- panel files that end before 2020-12-31:',[(S[j],D[np.nonzero(~np.isnan(C[:,j]))[0][-1]]) for j in range(len(S)) if np.isnan(C[-1,j])])
ID=json.load(open(OUT/'ident.json')); EW=V0['daily_gross']
ex=defaultdict(lambda:[0,0]); pre=[]; 
for l in L:
    if not l['end'] or not '2000'<=l['end']<'2021': continue
    rs=N.rem.get((l['ticker'],l['end']),{}).get('reason','?')
    if rs=='rename': continue
    ok=l['used'] and l['last']>=l['end'] or l['used'] and l['bars']>0
    if f"{l['ticker']}|{l['start']}" in ID['wrong']: ok=False
    k=(int(l['end'][:4]),rs); ex[k][0]+=1; ex[k][1]+=ok
    if ok and rs=='market cap':
        i=int(np.searchsorted(D,l['end'])); j=S.index(l['best']); a=i-252
        if a>=0 and not np.isnan(C[a,j]): pre.append((np.prod(1+np.nan_to_num(rg[a:i,j]))/np.prod(1+EW[a:i])-1,l['ticker'],l['end']))
        else: pre.append((np.nan,l['ticker'],l['end']))
rsn=['acquired','market cap','bankruptcy','domicile','spin-off']; print('--- index exits per year: total (with own prices in the panel)'); print('year',rsn)
for y in range(2000,2021): print(y,*[f"{ex[(y,k)][0]:3d} ({ex[(y,k)][1]})" for k in rsn])
print('sum',*[f"{sum(ex[(y,k)][0] for y in range(2000,2021))} ({sum(ex[(y,k)][1] for y in range(2000,2021))})" for k in rsn])
x=np.array([p[0] for p in pre if p[0]==p[0]]); print('covered size drop-outs: return relative to EW over the 252 sessions before exit: n %d mean %.1f%% median %.1f%%'%(len(x),100*x.mean(),100*np.median(x)))
m=M&(np.abs(rc)>.45)&(YR>=2000)[:,None]; print('--- events that stocks.py would print (|r|>45%, first 60 shown): count through 2020 =',int(m.sum()))
print('--- distribution days: 70%% dividend rule and Yahoo treatment, member days with dividend >8%% or odd split factor')
n=0
for j,s in enumerate(S):
    r=read(RAW/f'{s}.json'); g=r['meta']['gmtoffset']
    for v in r['events'].get('splits',{}).values():
        d=day(v['date'],g); f=v['numerator']/v['denominator']
        if d in IX and d>='2000' and M[IX[d],j]:
            i=IX[d]; q=DV[i,j]/pc[i,j]
            if q>.05 or (f<1 and rg[i,j]<-.08): print('  split+dividend/odd',d,s,'factor',round(f,4),'div/pc',round(q,3),'price r',round(C[i,j]/pc[i,j]-1,3),'code r',round(rc[i,j],3))
q=(DV/pc>.08)&M&(YR>=2000)[:,None]
for i,j in np.argwhere(q): print('  dividend',D[i],S[j],'div/pc %.3f price %.3f full %.3f code %.3f'%(DV[i,j]/pc[i,j],C[i,j]/pc[i,j]-1,rg[i,j],rc[i,j]))
sp=[]
for j,s in enumerate(S):
    r=read(RAW/f'{s}.json'); g=r['meta']['gmtoffset']
    for v in r['events'].get('splits',{}).values():
        d=day(v['date'],g); f=v['numerator']/v['denominator']
        if d in IX and '2000'<=d<'2020-11' and f>1.15 and abs(f-round(f*2)/2)>.02 and abs(f-4/3)>.01 and abs(f-1.25)>.01 and abs(f-1.2)>.001:
            i=IX[d]; a,b=np.nanmedian(V[max(i-60,0):i,j]),np.nanmedian(V[i+5:i+60,j]); sp.append((s,d,round(f,3),round(b/a,2)))
print('--- fractional spin-off factors >1.15: file volume after/before',sp); a=np.array([(np.log(x[2]),np.log(x[3])) for x in sp if x[3]>0]); print('median log factor %.2f, median log volume ratio %.2f (0 = volume unscaled, -factor = volume scaled up before the event)'%tuple(np.median(a,0)))
# cent grid: does the last month of 2020 sit on whole cents?  Only a count is reported.
i0=np.searchsorted(D,'2020-12-01'); off=0; tot=0
for j in range(len(S)):
    c=C[i0:,j]; c=c[~np.isnan(c)]
    if len(c)<10 or not M[-1,j]: continue
    tot+=1; off+=np.mean(np.abs(c*100-np.round(c*100))>.02)>.3
print('--- members on 2020-12-31 whose December 2020 closes are not whole cents (a later split has rescaled them):',off,'of',tot)
