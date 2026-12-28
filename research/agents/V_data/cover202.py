"""A1-06 for TRADABLE firms: share of 10-Q periods with an Item 2.02 8-K within 100 days after quarter end; only companies whose common stock was on a price window then (Sharadar master by CIK)."""
import sys, pandas as pd, numpy as np
S,O,A3=sys.argv[1:4]; F=pd.read_parquet(S+'/filings.parquet',columns=['cik','form','filingDate','reportDate','items','accessionNumber'])
m=pd.read_csv(A3+'/vendor/shar_tickers_stocks.csv',dtype=str,keep_default_na=False); m=m[m.category.str.contains('Common Stock')]; m['cik']=pd.to_numeric(m.secfilings.str.extract(r'CIK=0*(\d+)')[0]); 
for c in('firstpricedate','lastpricedate'): m[c]=pd.to_datetime(m[c]).astype('datetime64[ns]')
Q=F[F.form.isin(['10-Q','10-K'])&(F.reportDate.str.len()==10)&(F.reportDate>='2005-01-01')&(F.reportDate<'2020-10-01')].drop_duplicates(['cik','reportDate']).copy(); Q['e']=pd.to_datetime(Q.reportDate).astype('datetime64[ns]')
j=Q.merge(m[['cik','firstpricedate','lastpricedate','category']],on='cik'); j=j[(j.firstpricedate<=j.e)&(j.lastpricedate>=j.e+pd.Timedelta(days=45))].drop_duplicates(['cik','reportDate']); print('listed company-periods',len(j))
E=F[(F.form=='8-K')&F['items'].str.contains('2.02',regex=False)].copy(); E['d']=pd.to_datetime(E.filingDate).astype('datetime64[ns]')
x=pd.merge_asof(j.sort_values('e'),E[['cik','d']].sort_values('d'),left_on='e',right_on='d',by='cik',direction='forward',tolerance=pd.Timedelta(days=100)); x['hit']=x.d.notna(); x['dead']=x.lastpricedate<'2020-12-28'; x['dom']=x.category.str.startswith('Domestic')
t=x.groupby([x.e.dt.year,'dead']).hit.mean().unstack()*100; print(t.round(1).T.to_string()); print('all',round(100*x.hit.mean(),1))
f=pd.read_parquet(S+'/facts.parquet',columns=['cik','tag','end','val','form']); 
gap=(x.d-x.e).dt.days; print('days from quarter end to first 2.02: share within 10 days %.1f%%'%(100*(gap[x.hit]<=10).mean()),'median',gap.median())
