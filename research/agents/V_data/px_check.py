"""A3-F3/F4: 2008-09 prices, HF sample daily bars vs Yahoo pre-2021 files, for named symbols. Pre-2021 only."""
import sys, json, pandas as pd, numpy as np
A3,RAW=sys.argv[1:3]; h=pd.read_parquet(A3+'/hf_daily/part_2008-09.parquet'); print(h.sess.value_counts().to_dict(), h.ticker.nunique()); pd.set_option('display.width',200)
def ya(t):
    r=json.load(open(f'{RAW}/{t}.json'))['chart']['result'][0]; assert max(r['timestamp'])<1609459200
    return pd.DataFrame(r['indicators']['quote'][0],index=pd.to_datetime(r['timestamp'],unit='s').normalize()), r['meta'], r['events'].get('splits',{})
for t in('WM','EP','CB','ES','GIC','TFC'):
    x=h[(h.ticker==t)&(h.sess=='R')].set_index('date')
    try: y,m,s=ya(t)
    except FileNotFoundError: print(t,'no yahoo file'); continue
    j=x[['close']].join(y[['close']],rsuffix='_yahoo').dropna(); print(t,'HF rows',len(x),'Yahoo first',y.index.min().date(),'splits pre-2021',[(pd.to_datetime(v['date'],unit='s').date().isoformat(),v['splitRatio']) for v in s.values()]); print(j.iloc[[0,1,10,-1]].round(2).T.to_string() if len(j)>10 else j.round(2).T.to_string()); 
    if len(j)>5: print('   daily return corr',round(j.close.pct_change().corr(j.close_yahoo.pct_change()),2))
for t in('RF','DLR'):
    x=h[(h.ticker==t)&(h.date=='2008-09-29')]; print(t); print(x[['sess','m0','open','high','low','m1','close','vol','n']].to_string()); y,_,s=ya(t); print(y.loc['2008-09-26':'2008-10-01'].round(2).to_string(), s)
