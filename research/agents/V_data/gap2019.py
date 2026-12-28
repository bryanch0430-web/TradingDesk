import sys, pandas as pd, numpy as np
S,O=sys.argv[1:3]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik'); Z=pd.read_parquet(O+'/zip_announcements.parquet'); Z['cik']=Z.cik.astype(int)
b=set(zip(Z.cik,Z.accession_number)); K=F[F.form.isin(['8-K','8-K/A'])].copy(); K['inz']=[x in b for x in zip(K.cik,K.accessionNumber)]
x=K[~K.inz&(K.filingDate>='2017')]; print(len(x),'companies',x.cik.nunique()); print(x.filingDate.str[:7].value_counts().sort_index().to_dict()); print(x.filingDate.value_counts().head(12).to_dict())
print(x.sample(8,random_state=2)[['cik','accessionNumber','filingDate','reportDate','acceptanceDateTime','items','size']].to_string())
y=K[K.filingDate.str[:4]=='2019']; g=y.groupby('cik').agg(n=('inz','size'),miss=('inz',lambda s:(~s).sum())); print('2019 companies',len(g),'with some missing',int((g.miss>0).sum()),'all missing',int((g.miss==g.n).sum())); 
# duplicates in SEC list?  same cik + reportDate + size?
print('2019 missing rows whose cik also has a kept row with the same acceptance time', x[x.filingDate.str[:4]=='2019'].merge(K[K.inz],on=['cik','acceptanceDateTime']).shape[0])
print('missing rows with the same cik+reportDate kept', x[x.filingDate.str[:4]=='2019'].merge(K[K.inz][['cik','reportDate']].drop_duplicates(),on=['cik','reportDate']).shape[0])
m=K.merge(Z,left_on=['cik','accessionNumber'],right_on=['cik','accession_number']); d=(pd.to_datetime(m.acceptanceDateTime.str[:19]).dt.tz_localize('UTC')-pd.to_datetime(m.announced_at,utc=True)).dt.total_seconds()/3600; q=m[d.abs()>.1]; r=q.groupby('cik').size(); print(C.loc[r.index,['name','tickers']].assign(rows=r).to_string())
al=m.groupby('cik').size(); print('of all their 2.02 rows',al.loc[r.index].to_dict())
