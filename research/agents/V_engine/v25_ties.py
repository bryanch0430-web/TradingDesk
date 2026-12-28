"""S05 with the ORIGINAL tie order, then with one fixed random order of names per run (persistent, like the alphabet) and with a new random order each month."""
from env import *
import stocks
stocks.B=OUT;P=stocks.load();c0=e.IX['2000-01-03']
for k in('O','H','L','C','V','r','on','id'):P[k][:c0]=np.nan
P['DV'][:c0]=0;P['r'][c0]=np.nan;P['on'][c0]=np.nan;tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr
import round4 as q
sc=q.TR/q.rl(q.TR,252,'max')
def res(x):
    W5=q.mon(x,5);st=np.nonzero(~np.isnan(W5).all(1))[0][0]+1;r=e.sim(P,W5,6400);o=[]
    for s in('DISC','VAL'):m=e.seg(s,st);z=e.stats(r,m);o+=[z['cagr'],z['t'],q.ew(r,m)[1]]
    return o
print('original order: DISC CAGR %.1f t %.2f tEW %.2f | VAL CAGR %.1f t %.2f tEW %.2f'%tuple(res(sc)))
top=np.where(sc>=1,1.,0.);g=np.random.default_rng(4)
for lab,f in(('one fixed random order per run',lambda:g.random(sc.shape[1])[None,:]),('new random order each day',lambda:g.random(sc.shape))):
    v=np.array([res(sc+1e-9*top*f()) for _ in range(25)]);print(lab,'25 runs: DISC CAGR %.1f to %.1f, tEW %.1f to %.1f | VAL CAGR %.1f to %.1f, tEW %.1f to %.1f'%tuple(x for c in(0,2,3,5) for x in(v[:,c].min(),v[:,c].max())),'| passes both t gates (t>=1.65 against SPY and EW, DISC):',int(((v[:,1]>1.645)&(v[:,2]>1.645)).sum()))
