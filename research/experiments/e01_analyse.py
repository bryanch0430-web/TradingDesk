import pickle,json,math,numpy as np,engine as e
from e01_signals import LEV,NEW
R=pickle.load(open(e.ROOT/'data/research/e01_alerts.pkl','rb'));H=(1,3,5,10,20);T=e.T
def group(G):
    P=e.panel(G);C,O=P['TR'],P['O'];F={}
    for h in H:
        x=np.full(C.shape,np.nan);x[:T-h]=(1+P['id'][1:T-h+1])*(C[h:]/C[1:T-h+1])-1;F[h]=x
    A={}
    for j,s in enumerate(G):
        for d,a in R[s]:
            if a:
                t=e.IX[d]
                for c,b in a:
                    for k in(c,b):A.setdefault(k,np.zeros(C.shape,bool))[t,j]=True
    return P,F,A
def test(x,m,h,win):
    w=win[:,None]&~np.isnan(x);base=np.where(w,x,np.nan);b=np.nanmean(base,0);y=np.where(w&m,x-b,0);n=(w&m).sum()
    if n<30:return None
    mu=y.sum()/n;v=np.where(w&m,y-mu,0).sum(1);s=(v*v).sum()
    for k in range(1,h):s+=2*(1-k/h)*(v[k:]*v[:-k]).sum()
    raw=np.where(w&m,x,0).sum()/n;return n,100*raw,100*mu,mu/(math.sqrt(max(s,1e-30))/n)
out=[]
import warnings;warnings.filterwarnings('ignore')
for g,G in(('LEV',LEV),('NEW',NEW)):
    P,F,A=group(G);cost=np.mean([2*(1/1280+e.half(s)) for s in G])*100
    print(f'\n== {g} ({len(G)} 檔) 來回成本 {cost:.2f}%  | 每格:毛回報% / 超額%(t)')
    for sg in('DISC','VAL'):
        win=e.seg(sg)
        for k in ['BULL','BEAR']+sorted(set(A)-{'BULL','BEAR','NEUTRAL'}):
            z=[test(F[h],A[k],h,win) for h in H]
            out+= [(g,sg,k,h,*q) for h,q in zip(H,z) if q]
            if k in('BULL','BEAR') or any(q and abs(q[3])>=2.5 for q in z):print(f"{sg:4s} {k:22s} n={z[0][0] if z[0] else 0:6d} "+' | '.join('-' if not q else f"h{h}: {q[1]:+.2f}/{q[2]:+.2f}({q[3]:+.1f})" for h,q in zip(H,z)))
json.dump(out,open(e.ROOT/'research/results/e01.json','w'),default=float)
d={(o[0],o[1],o[2],o[3]):o for o in out};n=0;ok=[]
for (g,sg,k,h),o in d.items():
    if sg=='DISC' and k not in('BULL','BEAR'):
        n+=1;v=d.get((g,'VAL',k,h));c=.27 if g=='LEV' else .24
        if o[7]>=2 and o[6]>0 and o[5]>c:ok.append((g,k,h,'disc',round(o[6],2),round(o[7],1),'val',v and (round(v[6],2),round(v[7],1))))
print('\n設定數',n,'| Discovery t>=2 而且毛回報高於成本:',len(ok));[print('  ',x) for x in ok]
