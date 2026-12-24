import sys,time;from common import *
m=sys.argv[1];t0=time.time();P=np.full(Y.shape,np.nan)
if m=='gru':
    import torch;torch.set_num_threads(3);sd=int(sys.argv[2]);torch.manual_seed(sd)
    S=np.lib.stride_tricks.sliding_window_view(seq,20,axis=0);S=np.concatenate([np.full((19,)+S.shape[1:],np.nan),S]).transpose(0,1,3,2)
    ok&=np.isfinite(S).all((2,3));S=np.clip(S,-5,5)
step=3 if m=='gru' else 1
for y0 in range(2010,2027,step):
    s=np.searchsorted(D,f'{y0}-01-01');e=min(np.searchsorted(D,f'{y0+step}-01-01'),T)
    tr=ok&np.isfinite(Y);tr[max(0,s-1-H-6):]=False;tr[:np.searchsorted(D,'2000-01-01')]=False
    te=np.zeros_like(ok);te[s:e]=ok[s:e];lo,hi=np.percentile(Y[tr],[1,99]);yt=np.clip(Y[tr],lo,hi)
    if m=='ridge':
        from sklearn.linear_model import Ridge
        a,sg=X[tr].mean(0),X[tr].std(0);g=Ridge(alpha=1000).fit(np.clip((X[tr]-a)/sg,-5,5),yt);P[te]=g.predict(np.clip((X[te]-a)/sg,-5,5))
    elif m=='gbt':
        from sklearn.ensemble import HistGradientBoostingRegressor as G
        P[te]=G(max_depth=3,max_iter=200,learning_rate=.03,min_samples_leaf=200,early_stopping=False,random_state=0).fit(X[tr],yt).predict(X[te])
    else:
        a,q=yt.mean(),yt.std();xt=torch.tensor(S[tr],dtype=torch.float32);z=torch.tensor((yt-a)/q,dtype=torch.float32)
        class N(torch.nn.Module):
            def __init__(s):super().__init__();s.g=torch.nn.GRU(3,24,batch_first=True);s.o=torch.nn.Linear(24,1)
            def forward(s,v):return s.o(s.g(v)[0][:,-1])[:,0]
        n=N();o=torch.optim.AdamW(n.parameters(),lr=2e-3,weight_decay=1e-2)
        for ep in range(4):
            for i in torch.randperm(len(z)).split(512):
                o.zero_grad();((n(xt[i])-z[i])**2).mean().backward();o.step()
        with torch.no_grad():P[te]=n(torch.tensor(S[te],dtype=torch.float32)).numpy()*q+a
np.save(f'P_{"".join(sys.argv[1:])}.npy',P);print(sys.argv[1:],'%.0fs'%(time.time()-t0),np.isfinite(P).sum())
