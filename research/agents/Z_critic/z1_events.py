"""Event metadata only. No price, no return. Item 2.02 8-Ks of listed common stocks 2004-08..2020 (V_data/events_joined.parquet)
plus ZipLime session tags. 'dead' = last price DATE before 2020-12-28 (a listing date, not a price)."""
import csv, json, sys, pathlib
import numpy as np, pandas as pd
W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead'); V = W/'data/research/agents/V_data'
sys.path.insert(0, str(W/'research/agents/B2_universe/scripts'))
from common import DAYS   # SPY session dates to 2020-12-31
D = np.array(DAYS, dtype='datetime64[D]')
E = pd.read_parquet(V/'events_joined.parquet'); Z = pd.read_parquet(V/'zip_announcements.parquet')
Z['cik'] = Z.cik.astype(int)
E = E.merge(Z[['cik', 'accession_number', 'session', 'announced_date_et', 'announced_time_et']].rename(columns={'accession_number': 'accessionNumber'}), on=['cik', 'accessionNumber'])
E = E.drop_duplicates(['cik', 'accessionNumber']); E = E[E.y >= 2005]
a = pd.to_datetime(E.announced_date_et).values.astype('datetime64[D]'); r = pd.to_datetime(E.reportDate, errors='coerce').values.astype('datetime64[D]')
ok = ~np.isnat(r); E, a, r = E[ok], a[ok], r[ok]
E['lag'] = np.searchsorted(D, a) - np.searchsorted(D, r)   # sessions from report date to acceptance date
E['per'] = np.where(E.y < 2010, '2005-09', np.where(E.y < 2015, '2010-14', '2015-20'))
print('events', len(E), 'companies', E.cik.nunique())
print('\nA. session of acceptance, % of events'); print((100*pd.crosstab(E.y, E.session, normalize='index')).round(1).to_string())
print('\nB. C3 late filter: % dropped (acceptance more than one session after date of report)')
E['late'] = E.lag > 1; E['neg'] = E.lag < 0
t = E.pivot_table(index='per', columns='dead', values='late'); print((100*t).round(1).rename(columns={True: 'dead', False: 'alive'}).to_string()); print((100*E.groupby('y').late.mean()).round(1).to_dict())
print('report date after acceptance %', round(100*E.neg.mean(), 2))
print('\nC. same calendar day but accepted in market hours, plus after-close:'); s = E[E.lag == 0]; print((100*pd.crosstab(s.per, s.session, normalize='index')).round(1).to_string())
E = E.sort_values(['cik', 'd']); E['q'] = E.d.dt.to_period('Q'); g = E.groupby('cik').d; E['prev'] = g.diff().dt.days; E['next'] = -g.diff(-1).dt.days
print('\nD. two or more Item 2.02 filings'); f = E.drop_duplicates(['cik', 'q']); n = E.groupby(['cik', 'q']).size()
print('company-quarters', len(n), '% with 2+:', round(100*(n > 1).mean(), 1), '| events with an earlier one within 45 days %', round(100*(E.prev <= 45).mean(), 1), '| first-of-quarter followed within 45 days %', round(100*(f.next <= 45).mean(), 1))
print({k: round(100*v, 1) for k, v in f.assign(x=f.next <= 45).groupby('per').x.mean().items()})
print('\nE. clustering by week'); E['w'] = E.d.dt.to_period('W'); c = E.groupby(['q', 'w']).size().reset_index(name='n')
top = c.sort_values('n', ascending=False).groupby('q').head(4).groupby('q').n.sum()/c.groupby('q').n.sum(); print('share of a quarter in its 4 busiest weeks: mean %.2f' % top.mean(), '| effective weeks per quarter (1/HHI) %.1f' % c.groupby('q').n.apply(lambda x: x.sum()**2/(x**2).sum()).mean())
E.drop(columns=['q', 'w']).to_parquet(W/'data/research/agents/Z_critic/events.parquet')
