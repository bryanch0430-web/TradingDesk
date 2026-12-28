"""Bad prints in the HF minute set, all sampled symbols (large and small). A daily open (or high/low) that is >20% away from BOTH the previous close and the same day's close, which are within 10% of each other."""
import sys, pandas as pd, numpy as np
A3=sys.argv[1]
for ym in('2005-03','2008-09','2014-06','2019-03'):
    h=pd.read_parquet(f'{A3}/hf_daily/part_{ym}.parquet'); r=h[h.sess=='R'].sort_values(['ticker','date']).copy(); r['pc']=r.groupby('ticker').close.shift(); r=r[r.pc.notna()&(r.pc>=1)]
    calm=(r.close/r.pc-1).abs()<.10; f=lambda c:((r[c]/r.pc-1).abs()>.20)&((r[c]/r.close-1).abs()>.20)&calm
    liq=r.n>=100; print(ym,'stock-days',len(r),'tickers',r.ticker.nunique(),'bad open %.3f%%'%(100*f('open').mean()),'| >=100 bars: n',int(liq.sum()),'bad open %.3f%% high %.3f%% low %.3f%%'%tuple(100*f(c)[liq].mean() for c in('open','high','low')),'| <100 bars bad open %.3f%%'%(100*f('open')[~liq].mean()),'| median bars/day',r.n.median(),'share of days with <20 bars %.1f%%'%(100*(r.n<20).mean()))
