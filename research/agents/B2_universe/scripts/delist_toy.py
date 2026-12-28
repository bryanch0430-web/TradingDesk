"""Toy test of engine.sim: what does a holder get when a series stops? Made-up prices only."""
import os,sys
os.environ['RESEARCH_RAW']='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/macro/raw'
sys.path.insert(0,'C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/research/experiments')
import numpy as np, engine as e
assert e.DAYS[-1]<'2021'
T=e.T; C=np.full((T,2),100.); C[:,1]=100; C[1000:1010,0]=np.linspace(100,50,10); C[1010:,0]=np.nan   # stock 0 falls to 50 and then stops trading
O=C.copy(); pc=np.vstack([np.full((1,2),np.nan),C[:-1]]); P=dict(O=O,C=C,on=O/pc-1,id=C/O-1,syms=['X','Y'])
W=np.full((T,2),np.nan); W[990]=[1,0]; W[1050]=[0,1]
r=e.sim(P,W,1280); print('last sessions of trading',r['net'][1007:1010].round(4),'after the stop',set(r['net'][1011:1050].round(6)),'exit day',r['net'][1051].round(5),'trade',r['trades'][0])
