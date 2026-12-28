"""S&P 500 member events: how many exist, how many have the right company's Yahoo file, and is the gap related to the sign of the EPS surprise?
Metadata and SEC EPS only. No price, no return."""
import json, pathlib, numpy as np, pandas as pd
W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
E = pd.read_parquet(W/'data/research/agents/Z_critic/events.parquet')
R = pd.DataFrame(json.load(open(W/'data/research/agents/B2_universe/rows.json')))
# 13 spans that hold another company's prices (B2 F1)
UNTIL = {'MNST': '2008-12', 'PLD': '2011-07', 'BGEN': '2003-12', 'CB': '2016-02', 'JCI': '2016-10', 'IR': '2020-04', 'CNC': '2002-08', 'DD': '2017-10', 'T': '2005-12', 'WM': '2008-10', 'USB': '2001-03', 'JPM': '2001-02', 'TT': '2008-07'}
R['s'] = pd.to_datetime(R.start); R['e'] = pd.to_datetime(R.end.replace('', '2099-01-01')); R['zt'] = R.ticker.str.replace('-', '.', regex=False)
m = E[['cik', 'accessionNumber', 'zt', 'd', 'y', 'per', 'dead', 'late', 'prev']].merge(R[['zt', 's', 'e', 'used', 'first', 'last']], on='zt'); m = m[(m.s <= m.d) & (m.d < m.e)].drop_duplicates('accessionNumber')
ds = m.d.dt.strftime('%Y-%m-%d'); wrong = np.array([t in UNTIL and x[:7] < UNTIL[t] for t, x in zip(m.zt, ds)])
m['cov'] = m.used & ~wrong & (m['first'].fillna('9') <= ds) & (m['last'].fillna('0') >= ds)
print('member events under a wrong-company span', int((m.used & wrong).sum()))
f = m[~(m.prev <= 45) & ~m.late]
print('member events', len(m), 'after dropping late and repeat filings', len(f))
g = f.groupby('y').agg(events=('cov', 'size'), firms=('cik', 'nunique'), covered=('cov', 'mean')); g['per_firm'] = g.events/g.firms; print(g.round(3).T.to_string())
print('coverage by segment', f.groupby('per')['cov'].mean().round(3).to_dict(), '| events per quarter', (f.groupby('per').size()/f.groupby('per').y.nunique()/4).round(0).to_dict())
Q = pd.read_parquet(W/'data/research/agents/V_data/zip_earnings.parquet', columns=['accession_number', 'sue', 'eps_yoy_change', 'quarters'])
Q = Q[Q.quarters == 1].drop_duplicates('accession_number'); s = f.merge(Q, left_on='accessionNumber', right_on='accession_number'); s = s[s.sue.notna()]
s['pos'] = s.sue > 0; s['top'] = s.groupby(s.d.dt.to_period('Q')).sue.transform(lambda x: x >= x.quantile(.9))
t = s.groupby(['per', 'cov']).agg(n=('sue', 'size'), positive=('pos', 'mean'), top_decile=('top', 'mean'), median_sue=('sue', 'median')); print(t.round(3).to_string())
print('\nALL LISTED: events left after the late and repeat rules, per quarter'); a = E[~(E.prev <= 45) & ~E.late]; print((a.groupby('y').size()/4).round(0).astype(int).to_dict())
rng = np.random.default_rng(3); print('\nfirm-cluster bootstrap, covered minus missing (95% range)')
for p, x in s.groupby('per'):
    G = {k: v for k, v in x.groupby('cik')[['cov', 'pos', 'top']]}; ks = list(G); st = np.array([[(v['cov']).sum(), (~v['cov']).sum(), v.pos[v['cov']].sum(), v.pos[~v['cov']].sum(), v.top[v['cov']].sum(), v.top[~v['cov']].sum()] for v in G.values()], float)
    b = np.array([st[rng.integers(0, len(ks), len(ks))].sum(0) for _ in range(2000)]); f1 = b[:, 2]/b[:, 0]-b[:, 3]/b[:, 1]; f2 = b[:, 4]/b[:, 0]-b[:, 5]/b[:, 1]
    print(p, 'positive', np.percentile(100*f1, [2.5, 50, 97.5]).round(1), 'top decile', np.percentile(100*f2, [2.5, 50, 97.5]).round(1))
