"""A2-6/9/10/11 re-checks on the saved vendor samples (EPS and dates only, events before 2021)."""
import sys, json, pandas as pd, numpy as np
A2,O=sys.argv[1:3]; Z=pd.read_parquet(O+'/zip_announcements.parquet'); Z['cik']=Z.cik.astype(int); Z['d']=pd.to_datetime(Z.announced_date_et).astype('datetime64[ns]')
e=pd.DataFrame(json.load(open(A2+'/misc/eodhd_demo.json'))['earnings']); e['d']=pd.to_datetime(e.report_date); e=e[(e.d<'2021')]
a=e[e.code=='AAPL.US'].sort_values('d'); print(a[(a.d>='2007-10')&(a.d<='2008-08')][['report_date','actual','estimate','difference']].to_string()); print('1.76/28 =',round(1.76/28,4)); print('AAPL first',a.report_date.iloc[0],'MSFT first',e[e.code=='MSFT.US'].report_date.min())
av=pd.DataFrame(json.load(open(A2+'/av/ibm_earnings.json'))['quarterlyEarnings']); av['d']=pd.to_datetime(av.reportedDate)
for n,v,c in(('IBM AV',av,51143),('MSFT EOD',e[e.code=='MSFT.US'],789019),('AAPL EOD',a,320193)):
    v=v[(v.d>='2005')&(v.d<'2021')]; z=set(Z[Z.cik==c].d); print(n,len(v),'same day as an 8-K',v.d.isin(z).sum())
F=pd.read_parquet(A2+'/misc/finz_pre2021.parquet'); fc=set(pd.to_numeric(F.cik)); P=pd.read_parquet(O+'/events_joined.parquet',columns=['cik','dead','d']); P=P[P.d>='2005']; g=P.groupby('cik').dead.first(); print('FinzData covers listed 2.02 filers: dead %.1f%% alive %.1f%%'%(100*g[g].index.isin(fc).mean(),100*g[~g].index.isin(fc).mean()))
g=Z[Z.d>='2005'].groupby('cik').agg(last=('d','max'),n=('d','size'),t=('ticker',lambda s:set(s.dropna()))); q=g[(g['last']<'2014-04-01')&(g.n>=4)&(g.t.str.len()>0)]; V=pd.read_csv(A2+'/av/listing_delisted_2014.csv'); s=set(V[V.assetType=='Stock'].symbol.astype(str)); print('AV list hit',len(q),'%.3f'%q.t.map(lambda x:bool(x&s)).mean()); q2=q.index.intersection(P[P.dead].cik.unique()); print('  only exchange-listed dead',len(q2),'%.3f'%q.loc[q2].t.map(lambda x:bool(x&s)).mean())
