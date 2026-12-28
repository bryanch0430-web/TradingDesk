"""Minimal reproduction for K9: one synthetic stock, flat price, buy once and sell once with research/experiments/engine.py (not changed)."""
import os,sys,pathlib
W=pathlib.Path(sys.argv[1]);os.environ['RESEARCH_RAW']=str(W/'data/research/macro/raw');sys.path.insert(0,str(W/'research/experiments'))
import numpy as np,engine as e
sys.stdout.reconfigure(encoding='utf-8')
T=e.T;print('sessions',T,e.DAYS[-1])
def run(price,plan,mult):
    x=np.full((T,1),float(price));P=dict(O=x,on=np.zeros((T,1)),id=np.zeros((T,1)),syms=['ZZZZ'])
    W_=np.full((T,1),np.nan);W_[10]=1.;W_[30]=0.;r=e.sim(P,W_,1280.,plan=plan,mult=mult);return -1280*(np.prod(1+r['net'])-1),len(r['trades'])
for p in(5,50):
    for plan in('fixed','tiered'):print(f'price {p} {plan}: engine round trip USD 1x {run(p,plan,1.)[0]:.2f}, 2x {run(p,plan,2.)[0]:.2f}')
print('half-spread the engine gives any single stock:',e.half('ZZZZ')*1e4,'bps')
