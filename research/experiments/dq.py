import engine as e,json,numpy as np
from collections import Counter
n=0
for f in sorted(e.RAW.glob('*.json')):
    s=f.stem.replace('_','^') if f.stem.startswith('_') else f.stem
    b=e.load(s);d=sorted(b);n+=1
    if s.startswith('^'):print(s,d[0],d[-1],len(d));continue
    A=np.array([b[x] for x in d]);bad=((A[:,2]>np.minimum(A[:,0],A[:,3])*1.0001)|(A[:,1]<np.maximum(A[:,0],A[:,3])*.9999)).sum()
    miss=[x for x in e.DAYS if d[0]<=x<=d[-1] and x not in b];r=np.abs(A[1:,3]/A[:-1,3]-1);same=(A[:,0]==A[:,3]).mean()
    print(f"{s:5s} {d[0]} {d[-1]} n={len(d)} badOHLC={bad} missing={len(miss)} maxmove={r.max():.2f}@{d[int(r.argmax())+1]} o==c {100*same:.1f}% zero-vol {(A[:,4]==0).sum()} divs {(A[:,5]>0).sum()}")
