"""A3-F3 re-check with own code: HF daily closes vs Yahoo (pre-2021), and whether the 'missing' auction print sits in a later bar.
rule0 = A3's (close of 16:00 bar else last regular bar); rule1 = open of 16:00 bar, else open of the first bar 16:01-16:15, else last regular bar."""
import sys, json, pathlib, pandas as pd, numpy as np
A3,RAW=sys.argv[1:3]; BAD={'2005-03':['DHI','EOG'],'2008-09':['CB','EP','ES','GIC','TFC','WM'],'2014-06':['AAPL','UNP'],'2019-03':['FMC']}
for ym,bad in BAD.items():
    h=pd.read_parquet(f'{A3}/hf_daily/part_{ym}.parquet'); p={s:h[h.sess==s].set_index(['ticker','date']) for s in 'RCAP'}; L=[]
    for t in sorted(set(h.ticker)):
        f=pathlib.Path(RAW)/f'{t}.json'
        if not f.exists(): continue
        r=json.loads(f.read_text())['chart']['result'][0]; assert max(r['timestamp'])<1609459200
        y=pd.DataFrame(r['indicators']['quote'][0],index=pd.to_datetime(r['timestamp'],unit='s').normalize())[['open','close','volume']].add_prefix('y_'); y.index.name='date'
        if t in p['R'].index.get_level_values(0): x=p['R'].loc[t].join(y,how='inner')
        else: continue
        for s in 'CA': x=x.join(p[s].loc[t][['m0','open','close','vol']].add_prefix(s) if t in p[s].index.get_level_values(0) else pd.DataFrame(columns=[s+c for c in('m0','open','close','vol')],index=pd.DatetimeIndex([],name='date'),dtype=float))
        x['t']=t; L.append(x.reset_index())
    z=pd.concat(L); k=(z.y_close/z.close).groupby(z.t).transform('median'); z['k']=k; g=z[~z.t.isin(bad)].copy()
    late=(g.Am0<=975); r0=g.Cclose.fillna(g.close); r1=g.Copen.fillna(g.Aopen.where(late)).fillna(g.close)
    for n,c in(('A3 rule',r0),('auction-print rule',r1)):
        e=(c*g.k/g.y_close-1).abs()*1e4; print(ym,n,'n',len(e),'tick',g.t.nunique(),'median %.1f bp, 99pct %.0f, >5%%: %d, within 10bp %.3f'%(e.median(),e.quantile(.99),(e>500).sum(),(e<=10).mean()))
    eo=(g.open*g.k/g.y_open-1).abs()*1e4; print('   opens >5%:',int((eo>500).sum()),'median %.1f'%eo.median(),'scale !=1:',int((z.groupby('t').k.first().sub(1).abs()>.005).sum()),'of',z.t.nunique())
    if ym=='2008-09':
        b=g[eo>500]; print(b[['t','date','m0','open','y_open','k']].assign(y=(b.y_open/b.k).round(2)).drop(columns='y_open').head(18).to_string())
