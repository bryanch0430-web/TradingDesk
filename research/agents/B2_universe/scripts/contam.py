"""(1) Would stocks.py link the never-requested symbols once they are downloaded? (2) How often do wrong-company series sit in the 12-1 momentum top 5?  Ranks only, no performance."""
import json
from common import *
import replica as R, entity as N
cur=json.load(open(OUT/'missing_rows.json')); no=[];yes=[]
for q in cur:
    if q[6]!='current symbol never requested': continue
    x=N.iv[(q[0],q[2])]; c=x; chain=[x[0]]
    while (c[0],c[3]) in R.nx and len(chain)<6: c=R.nx[(c[0],c[3])]; chain.append(c[0])
    chain.append(R.MAN.get(chain[-1],chain[-1])); t=q[4].split('>')[-1]; (yes if t in chain else no).append((q[0],t,'code chain '+'>'.join(dict.fromkeys(chain)),q[7]))
print('linked once downloaded',len(yes),sum(v[3] for v in yes),yes); print('still NOT linked',len(no),sum(v[3] for v in no),no)
Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M']; A=Z['A']; C=A[...,3]; DV=np.nan_to_num(A[...,5]); pc=np.vstack([np.full((1,len(S)),np.nan),C[:-1]]); r=(C+.7*DV)/pc-1
TR=np.cumprod(1+np.nan_to_num(r),0); TR[np.isnan(C)]=np.nan; ID=json.load(open(OUT/'ident.json'))['harm']
H=np.zeros_like(M)
for s,v in ID.items():
    for a,b in v: H[(D>=a)&(D<b),S.index(s)]=True
H&=M; from collections import Counter; hit=Counter(); n=0; mo=np.array([d[5:7] for d in D]); E=np.nonzero(np.append(mo[1:]!=mo[:-1],False)&(D>='2000'))[0]; months=0
for t in E:
    sc=np.where(M[t]&~np.isnan(C[t]),TR[t-21]/TR[t-252]-1,np.nan); o=np.argsort(-np.where(np.isnan(sc),-9e9,sc))[:5]; b=[S[j] for j in o if H[t,j]]; months+=1; n+=bool(b); hit.update((s,D[t][:4]) for s in b)
print('month-ends',months,'with a wrong-company name in the momentum top 5:',n,dict(hit)); d=[t for t in E if D[t]<'2015']; print('2000-2014 month-ends',len(d))
