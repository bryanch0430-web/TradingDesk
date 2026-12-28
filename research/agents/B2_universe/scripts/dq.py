"""Price, split, dividend, volume and gap checks on member days 2000-2020."""
import json, sys
from collections import Counter
from common import *
import replica as R, entity as N
Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M']; A=Z['A']; O,H,L,C,V,DV=[A[...,k] for k in range(6)]
DV=np.nan_to_num(DV); pc=np.vstack([np.full((1,len(S)),np.nan),C[:-1]]); r=C/pc-1; rt=(C+DV)/pc-1
Mlag=np.vstack([np.zeros((1,len(S)),bool),M[:-1]])
Y=range(2000,2021); out={}
print('--- per year, panel members'); print('year names  >25% >45%  zeroVol flatOHLC badOHLC  missingBars NaNret  divs>8%  splits')
splits=[]; lostdiv=Counter(); divx=[]; bad_all=Counter(); dropped=Counter()
for j,s in enumerate(S):
    rr=read(RAW/f'{s}.json'); g=rr['meta'].get('gmtoffset',-18000); o,bad,lost=bars(rr); bad_all.update(bad)
    for k,v in lost.items():
        if '2000'<=k<'2021': lostdiv[k[:4]]+=1; dropped[(s,k,round(v,3))]+=1
    for e in rr['events'].get('splits',{}).values():
        d=day(e['date'],g)
        if d<'2000-01-01' or d not in IX: continue
        i=IX[d]; f=e['numerator']/e['denominator']; near=[(r[t,j],t) for t in range(i-2,min(i+3,T)) if not np.isnan(r[t,j])]
        vb=np.nanmedian(V[max(i-20,0):i,j]) if i else np.nan; va=np.nanmedian(V[i:i+20,j]); mem=bool(M[i,j])
        splits.append(dict(s=s,d=d,f=f,mem=mem,r0=float(r[i,j]),worst=float(max(near,key=lambda x:abs(x[0]))[0]) if near else None,vr=float(va/vb) if vb else None))
gaps=[]
for j,s in enumerate(S):
    f=np.nonzero(~np.isnan(C[:,j]))[0]; a=f[0]
    g=[t for t in range(a,f[-1]+1) if np.isnan(C[t,j]) and D[t]>='2000']; gaps+= [(s,int(t)) for t in g]
gy=Counter(int(D[t][:4]) for _,t in gaps)
for y in Y:
    m=(YR==y)[:,None]&Mlag; x=r[m]; sp=[q for q in splits if q['d'][:4]==str(y) and q['mem']]
    flat=((O==H)&(H==L)&(L==C))[m].sum(); badb=((L>np.minimum(O,C)*1.0001)|(H<np.maximum(O,C)*.9999))[m].sum()
    dy=np.nan_to_num(DV/pc)[m]
    n=np.unique(np.nonzero(m)[1]).size
    out[y]=[n,int((np.abs(x)>.25).sum()),int((np.abs(x)>.45).sum()),int((V[m]==0).sum()),int(flat),int(badb),gy.get(y,0),int(np.isnan(x).sum()),int((dy>.08).sum()),len(sp)]
    print(y,*[f'{v:7d}' for v in out[y]])
print('bars dropped by loader (all history)',dict(bad_all)); print('dividends on a day with no bar',dict(lostdiv),list(dropped)[:20])
print('gap names',Counter(s for s,_ in gaps).most_common(15))
print('--- |r|>45% on member days'); 
for t,j in np.argwhere((np.abs(r)>.45)&Mlag&(YR>=2000)[:,None]): print('  ',D[t],S[j],f'{r[t,j]:+.2f}','O/pc',f'{O[t,j]/pc[t,j]-1:+.2f}','next',f'{r[t+1,j] if t+1<T else np.nan:+.2f}','DV',round(DV[t,j],3),'vol x',round(V[t,j]/np.nanmedian(V[max(t-50,0):t,j]),1))
print('--- splits',len(splits),'of which member',sum(q['mem'] for q in splits)); 
for q in splits:
    lr=np.log(q['f']); w=q['worst']
    if w is not None and (abs(np.log1p(w))>.18 and abs(abs(np.log1p(w))-abs(lr))<.12 or abs(lr)<.18 and abs(lr)>0): print('  check',q)
vr=[(np.log(q['f']),np.log(q['vr'])) for q in splits if q['vr'] and q['vr']>0 and q['f']>=1.5]; a=np.array(vr); print('volume continuity at splits >=1.5: median log(vol after/before) %.3f ; log ratio if unadjusted %.3f ; n %d'%(np.median(a[:,1]),np.median(a[:,0]),len(a)))
print('--- dividends >8% of prior close, member days')
for t,j in np.argwhere((np.nan_to_num(DV/pc)>.08)&(YR>=2000)[:,None]&M): print('  ',D[t],S[j],'div/pc',round(DV[t,j]/pc[t,j],3),'price r',f'{r[t,j]:+.3f}','with div',f'{rt[t,j]:+.3f}')
yl=[]
for y in Y:
    m=YR==y
    for j in range(len(S)):
        if M[m,j].sum()>200:
            q=DV[m,j].sum()/np.nanmean(C[m,j])
            if q>.15: yl.append((y,S[j],round(q,2)))
print('annual dividend/avg price >15%',yl)
json.dump(dict(years=out,splits=splits,gaps=gaps),open(OUT/'dq.json','w'),default=float)
