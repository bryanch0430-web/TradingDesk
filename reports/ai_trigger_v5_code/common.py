import json,numpy as np
L=lambda p:{b[0]:b[1:6] for b in json.load(open(p))['bars']}
U=['SPY','SMH','XLK','XLF','IBB','IWM','XLE'];F=['UPRO','SOXL','TECL','FAS','LABU','TNA','ERX']
spy=L('idx/SPY.json');days=sorted(spy);D=np.array(days);T=len(days);H=5
def arr(d):return np.array([d.get(k,[np.nan]*5) for k in days],float)
A=np.stack([arr(L(f'idx/{u}.json')) for u in U],1)
x=arr(L('idx/XBI.json'));cut=np.searchsorted(D,'2009-01-02');late=D>='2009-01-02'
def roll(v,n,f):
    o=np.full(v.shape,np.nan);w=np.lib.stride_tricks.sliding_window_view(v,n,axis=0);o[n-1:]=f(w,axis=-1);return o
def lag(v,n):
    o=np.full(v.shape,np.nan);o[n:]=v[:-n];return o
def feats(A):
    O,Hi,Lo,C,V=[A[...,i] for i in range(5)];r=C/lag(C,1)-1;vol=roll(r,20,np.std)
    f=[(C/lag(C,n)-1)/(vol*np.sqrt(n)) for n in(1,5,20,63,252)];sma=roll(C,200,np.mean);f.append((C/sma-1)/vol/10)
    f.append(np.where(Hi>Lo,(C-Lo)/np.where(Hi>Lo,Hi-Lo,1),.5))
    d=r;up=np.nan_to_num(np.maximum(d,0));dn=np.nan_to_num(np.maximum(-d,0));au=up.copy();ad=dn.copy()
    for i in range(1,len(C)):au[i]=(au[i-1]+up[i])/2;ad[i]=(ad[i-1]+dn[i])/2
    f.append(au/(au+ad+1e-12));f.append(vol*16);f.append(vol/roll(vol,252,np.median))
    seq=np.stack([r/vol,(Hi/Lo-1)/vol,np.log(np.maximum(V,1)/np.maximum(roll(V,20,np.mean),1))],-1)
    return np.stack(f,-1),seq,(C>sma).astype(float),C/lag(C,63)-1,O,C,sma
f,seq,up,m63,O,C,sma=feats(A);fx,sx,ux,mx,Ox,Cx,smx=feats(x[:,None,:]);b=4
for a,z in((f,fx),(seq,sx),(up,ux),(m63,mx)):a[late,b]=z[late,0]
Oi=O.copy();Oi[late,b]=Ox[late,0]
vx=np.array([spy and 0]*T,float);V=L('idx/VIX.json');vx=np.array([V.get(k,[np.nan]*5)[3] for k in days],float)
tn=L('idx/TNX.json');ty=np.array([tn.get(k,[np.nan]*5)[3] for k in days],float)
for q in(vx,ty):
    for i in range(1,T):
        if np.isnan(q[i]):q[i]=q[i-1]
ext=np.stack([vx/20,vx/roll(vx,10,np.mean),ty-lag(ty,20),up.mean(1)],-1)
rk=np.argsort(np.argsort(np.nan_to_num(m63,nan=-9),1),1)/6
X=np.concatenate([f,np.repeat(ext[:,None],7,1),rk[...,None]],-1)
def fwd(O):
    y=np.full(O.shape,np.nan);y[:T-1-H]=O[1+H:]/O[1:T-H]-1;return y
Y=3*fwd(Oi);Y[cut-1-H:cut,b]=np.nan
RO=np.stack([arr(L(f'lev/{s}.json'))[:,0] for s in F],1);RC=np.stack([arr(L(f'lev/{s}.json'))[:,3] for s in F],1);R=fwd(RO)
ok=np.isfinite(X).all(-1);yr=np.array([int(k[:4]) for k in days])
