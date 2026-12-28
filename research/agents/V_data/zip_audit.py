"""Audit ZipLime 8-K table against the real SEC submissions.zip (lead's filings.parquet): events and clocks, by accession number."""
import sys, pandas as pd, numpy as np
S,O=sys.argv[1:3]; F=pd.read_parquet(S+'/filings.parquet'); C=pd.read_parquet(S+'/companies.parquet').set_index('cik'); Z=pd.read_parquet(O+'/zip_announcements.parquet')
Z['cik']=Z.cik.astype(int); print(Z.form.value_counts().to_dict(), Z.acceptance_source.value_counts().to_dict(), Z.ticker_confidence.value_counts(dropna=False).to_dict())
K=F[F.form.isin(['8-K','8-K/A'])].copy()
a=set(zip(K.cik,K.accessionNumber)); b=set(zip(Z.cik,Z.accession_number)); print('SEC',len(a),'Zip',len(b),'both',len(a&b),'only SEC',len(a-b),'only Zip',len(b-a))
K['inz']=[x in b for x in zip(K.cik,K.accessionNumber)]; print((pd.crosstab(K.filingDate.str[:4],K.inz,normalize='index')*100).round(2).to_string()); print('8-K only coverage %.3f%%'%(100*K[K.form=='8-K'].inz.mean()), '8-K/A',100*K[K.form=='8-K/A'].inz.mean())
m=K.merge(Z,left_on=['cik','accessionNumber'],right_on=['cik','accession_number'],suffixes=('','_z'))
u=pd.to_datetime(m.acceptanceDateTime.str[:19]).dt.tz_localize('UTC'); d=(u-pd.to_datetime(m.announced_at,utc=True)).dt.total_seconds()/3600; m['dh']=d
print('SEC zip (read as UTC) minus ZipLime, hours:',d.round(2).value_counts().head(8).to_dict(),'exact within 1 min %.3f%%'%(100*(d.abs()<1/60).mean()))
print('by source',m.groupby('acceptance_source').dh.apply(lambda s:(s.abs()<1/60).mean()).to_dict())
h=C.tickers.fillna('').str.replace('|','',regex=False).str.len()>0; m['has']=m.cik.map(h); print('exact match by has-ticker-now',m.groupby('has').dh.apply(lambda s:(s.abs()<1/60).mean()).to_dict())
o=m[m.dh.abs()>1/60]; print('non matching sample'); print(o[['cik','filingDate','acceptanceDateTime','announced_at','acceptance_source','dh']].sample(min(8,len(o)),random_state=1).to_string()); print('non-matching companies',o.cik.nunique())
Y=Z[(pd.to_datetime(Z.announced_date_et)>='2005-01-01')]; print('A2 numbers: rows 2005-20',len(Y),'2005 companies',Y[pd.to_datetime(Y.announced_date_et).dt.year==2005].cik.nunique(),'2020',Y[pd.to_datetime(Y.announced_date_et).dt.year==2020].cik.nunique())
# first tradeable session vs filing date
ft=pd.to_datetime(Z.first_tradeable_session); an=pd.to_datetime(Z.announced_date_et); print('pre_market rows with first_tradeable same day',((ft==an)&(Z.session=='pre_market')).sum(),'market_hours same day',((ft==an)&(Z.session=='market_hours')).sum(),'after_close same day',((ft==an)&(Z.session=='after_close')).sum())
