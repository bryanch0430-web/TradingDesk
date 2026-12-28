"""Does the choice among tied names depend on the processor features numpy may use? Same data, same code; run once normally and once with NPY_DISABLE_CPU_FEATURES. Also ties inside strategies.slots with decile ranks."""
from env import *
import stocks,strategies as s,hashlib,os
print('disabled features:',os.environ.get('NPY_DISABLE_CPU_FEATURES','none'))
T=e.T;g=np.random.default_rng(0);dec=g.integers(0,10,500).astype(float);ent=np.zeros((T,500),bool);ent[300]=True;rk=np.full((T,500),np.nan);rk[300]=dec
W0=s.slots(dict(C=np.ones((T,500))),ent,rk,np.zeros((T,500),bool),5,50);got=np.nonzero(np.nan_to_num(W0[300]))[0];best=np.nonzero(dec==0)[0]
print('slots, 500 names in deciles,',len(best),'tied in the best one: chosen',list(map(int,got)),'| first in column order would be',list(map(int,best[:5])))
stocks.B=OUT;P=stocks.load();c0=e.IX['2000-01-03']
for k in('O','H','L','C','V','r','on','id'):P[k][:c0]=np.nan
P['DV'][:c0]=0;P['r'][c0]=np.nan;P['on'][c0]=np.nan;tr=np.cumprod(1+np.nan_to_num(P['r']),0);tr[np.isnan(P['C'])]=np.nan;P['TR']=tr
import round4 as q
for i in('S04','S05'):
    Wt=q.R[i][1](5);st=np.nonzero(~np.isnan(Wt).all(1))[0][0]+1;r=e.sim(P,Wt,6400);print(i,'weights hash',hashlib.md5(np.nan_to_num(Wt,nan=-1).tobytes()).hexdigest()[:8],{x:(round(float(e.stats(r,e.seg(x,st))['cagr']),2),round(float(e.stats(r,e.seg(x,st))['t']),2)) for x in('DISC','VAL')})
sc=np.where(q.M&~np.isnan(q.C),q.TR/q.rl(q.TR,252,'max'),np.nan);W5=q.nan*np.ones(q.C.shape)
for t in np.nonzero(e.MEND)[0]:
    if (~np.isnan(sc[t])).sum()<100:continue
    W5[t]=0;W5[t,np.argsort(-np.where(np.isnan(sc[t]),-9e9,sc[t]),kind='stable')[:5]]=.2
st=np.nonzero(~np.isnan(W5).all(1))[0][0]+1;r=e.sim(P,W5,6400);print('S05 with a stable sort (truly alphabetical):',{x:(round(float(e.stats(r,e.seg(x,st))['cagr']),2),round(float(e.stats(r,e.seg(x,st))['t']),2)) for x in('DISC','VAL')})
