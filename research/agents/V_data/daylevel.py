"""A1's rule: enter at the open of the first NYSE session AFTER filingDate. Is it ever earlier than SEC acceptance? (header times from ZipLime). Also ZipLime's own first_tradeable_session trap."""
import sys, pandas as pd, numpy as np, exchange_calendars as xc
S,O=sys.argv[1:3]; F=pd.read_parquet(S+'/filings.parquet',columns=['cik','accessionNumber','form','filingDate','items']); Z=pd.read_parquet(O+'/zip_announcements.parquet'); Z['cik']=Z.cik.astype(int)
m=F[F.form=='8-K'].merge(Z,left_on=['cik','accessionNumber'],right_on=['cik','accession_number']); m=m[(m.filingDate>='2004-08-23')&(m.filingDate<'2020-12-20')]
cal=xc.get_calendar('XNYS',start='2003-01-01',end='2021-01-10'); s=cal.sessions; op=cal.opens
i=s.searchsorted(pd.to_datetime(m.filingDate).values,side='right'); m['entry']=op.iloc[i].values; m['entry']=pd.to_datetime(m.entry,utc=True); an=pd.to_datetime(m.announced_at,utc=True)
bad=m[an>=m.entry]; print('events',len(m),'accepted after the rule\'s entry open',len(bad)); print(bad[['cik','filingDate','announced_at','entry','ticker']].head(15).to_string())
fs=pd.to_datetime(m.first_tradeable_session); fo=pd.to_datetime(pd.Series(op.reindex(fs.values).values),utc=True); L=(an.values>=fo.values); print('ZipLime first_tradeable_session: accepted AFTER that session\'s open: %.1f%% (all of them market_hours: %s)'%(100*L.mean(),dict(m[L].session.value_counts())))
