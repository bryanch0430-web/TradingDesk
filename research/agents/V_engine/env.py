"""Loads the project's engine read-only on development files. Refuses anything after 2020-12-31."""
import os,sys,pathlib
sys.dont_write_bytecode=True
W=pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
os.environ['RESEARCH_RAW']=str(W/'data/research/macro/raw')
sys.path.insert(0,str(W/'research/experiments'))
import numpy as np
import engine as e
assert e.DAYS[-1]=='2020-12-31'
_seg=e.seg
def seg(n,*a,**k):
    assert n!='HOLD'; return _seg(n,*a,**k)
e.seg=seg
OUT=W/'data/research/agents/V_engine'
def panel(O,C,DV=None,syms=None):
    "Calls the ORIGINAL engine.panel code by feeding it a fake load(), so lines 28-38 are the code under test."
    T,N=O.shape;DV=np.zeros((T,N)) if DV is None else DV;syms=syms or [f'S{j}' for j in range(N)]
    old=(e.T,e.IX,e.load);days=[f'd{t:05d}' for t in range(T)]
    e.T=T;e.IX={d:i for i,d in enumerate(days)}
    e.load=lambda s:{days[t]:[O[t,syms.index(s)],max(O[t,syms.index(s)],C[t,syms.index(s)]),min(O[t,syms.index(s)],C[t,syms.index(s)]),C[t,syms.index(s)],1e6,DV[t,syms.index(s)]] for t in range(T) if O[t,syms.index(s)]==O[t,syms.index(s)]}
    try:return e.panel(syms)
    finally:e.T,e.IX,e.load=old
def sim(P,Wt,cap,**k):
    old=e.T;e.T=len(Wt)
    try:return e.sim(P,np.asarray(Wt,float),cap,**k)
    finally:e.T=old
