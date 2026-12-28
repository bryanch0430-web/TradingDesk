"""Is the HF set unadjusted for ALL sampled names? Expected factor from Yahoo split events between the month and 2020-12-31, against the measured scale."""
import sys, json, pathlib, pandas as pd, numpy as np
A3,RAW=sys.argv[1:3]; tot=0; odd=[]
for ym in('2005-03','2008-09','2014-06','2019-03'):
    h=pd.read_parquet(f'{A3}/hf_daily/part_{ym}.parquet'); h=h[h.sess=='R']; end=pd.Timestamp(ym+'-01')+pd.offsets.MonthEnd(0)
    for t,x in h.groupby('ticker'):
        f=pathlib.Path(RAW)/f'{t}.json'
        if not f.exists(): continue
        r=json.loads(f.read_text())['chart']['result'][0]; assert max(r['timestamp'])<1609459200
        y=pd.Series(r['indicators']['quote'][0]['close'],index=pd.to_datetime(r['timestamp'],unit='s').normalize()); k=(y.reindex(x.date).values/x.close.values); k=np.nanmedian(k) if np.isfinite(k).any() else np.nan
        e=1.
        for s in r['events'].get('splits',{}).values():
            if pd.to_datetime(s['date'],unit='s')>end: e*=s['denominator']/s['numerator']
        if e!=1 and np.isfinite(k):
            tot+=1; 
            if abs(k/e-1)>.03: odd.append((ym,t,round(k,4),round(e,4),round(k/e,3)))
print('ticker-months with a later pre-2021 split',tot,'where the HF price is NOT on the unadjusted basis implied by Yahoo splits:',len(odd)); print(odd)
