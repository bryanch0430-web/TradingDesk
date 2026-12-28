"""A1-07 by my own count: business-day gap between the company's own 'date of report' and filingDate, Item 2.02 8-Ks."""
import sys, pandas as pd, numpy as np
S,O=sys.argv[1:3]; F=pd.read_parquet(S+'/filings.parquet'); P=pd.read_parquet(O+'/events_joined.parquet',columns=['cik','accessionNumber','priced'])
E=F[(F.form=='8-K')&F['items'].str.contains('2.02',regex=False)&(F.reportDate!='')].merge(P,on=['cik','accessionNumber']); E=E[E.reportDate.str.len()==10]
a=pd.to_datetime(E.reportDate,errors='coerce'); b=pd.to_datetime(E.filingDate); ok=a.notna(); E=E[ok]; g=np.busday_count(a[ok].values.astype('datetime64[D]'),b[ok].values.astype('datetime64[D]')); E['g']=np.clip(g,-1,6)
for lab,q in(('2010-02..2015-12, exchange-listed common',(E.filingDate>='2010-02')&(E.filingDate<'2016')&E.priced),('2004-08..2009',(E.filingDate<'2010')&E.priced),('2016-2020',(E.filingDate>='2016')&E.priced),('all not listed',~E.priced)): print(lab,int(q.sum()),(E[q].g.value_counts(normalize=True).sort_index()*100).round(2).to_dict())
