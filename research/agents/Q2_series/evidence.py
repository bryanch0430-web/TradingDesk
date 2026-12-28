"""Outside evidence for a list of possible splits. No verdict of the builder is read here.

  sec      ratio of one period's diluted shares reported after the day to the same period's figure before it
  (facts.parquet)
  eps      the same from per-share earnings, inverted
  y        Yahoo split event within 3 days
  items    8-K items filed from 45 days before to 6 days after, with the distance in days (submissions.zip)
usage: python evidence.py <table with i, d, cik, root> <out>
"""

import json
import sys
import zipfile

import numpy as np
import pandas as pd

from q2 import OUT, SEC, yahoo


def restated(x: pd.DataFrame) -> pd.DataFrame:
    """Median restatement ratio in shares and in EPS over all periods reported on both sides of the day."""
    f = pd.read_parquet(SEC / 'facts.parquet', columns=['cik', 'tag', 'start', 'end', 'val', 'filed'])
    f = f[
        f.cik.isin(x.cik.dropna().astype(int))
        & f.tag.isin(['shd', 'epsd', 'epsb', 'epsbd'])
        & (f.val != 0)
        & (f.filed < '2021')
    ]
    f = f.assign(filed=pd.to_datetime(f.filed), kind=np.where(f.tag == 'shd', 'sec', 'eps'))
    m = x[['i', 'd', 'cik']].dropna().merge(f, on='cik')
    key = ['i', 'kind', 'tag', 'start', 'end']
    a = m[m.filed < m.d].sort_values('filed').drop_duplicates(key, keep='last')
    b = (
        m[(m.filed >= m.d) & (m.filed <= m.d + pd.Timedelta(days=500))]
        .sort_values('filed')
        .drop_duplicates(key)
    )
    z = a.merge(b[[*key, 'val', 'filed']], on=key, suffixes=('', '2'))
    z = z[np.sign(z.val) == np.sign(z.val2)]
    z['q'] = np.where(z.kind == 'sec', z.val2 / z.val, z.val / z.val2)
    g = z.groupby(['i', 'kind']).q.agg(['median', 'size']).unstack()
    g.columns = [f'{k}_{"n" if s == "size" else "r"}' for s, k in g.columns]
    return g


def filings(x: pd.DataFrame, before: int = 45, after: int = 6) -> pd.Series:
    """8-K items around the day, as text."""
    out = {}
    with zipfile.ZipFile(SEC / 'submissions.zip') as z:
        have = set(z.namelist())
        for cik, g in x.dropna(subset=['cik']).groupby('cik'):
            name = f'CIK{int(cik):010d}.json'
            if name not in have:
                continue
            j = json.loads(z.read(name))
            parts = [pd.DataFrame(j['filings']['recent'])]
            lo, hi = (
                (g.d.min() - pd.Timedelta(days=90)).strftime('%Y-%m-%d'),
                (g.d.max() + pd.Timedelta(days=20)).strftime('%Y-%m-%d'),
            )
            for k in j['filings'].get('files', []):
                if k['filingFrom'] <= hi and k['filingTo'] >= lo and k['name'] in have:
                    parts.append(pd.DataFrame(json.loads(z.read(k['name']))))
            f = pd.concat(parts, ignore_index=True)
            if not len(f):
                continue
            f = f[
                (f.filingDate < '2021')
                & f.form.str.startswith(('8-K', '6-K', '8-A12', '424', 'DEF 14C', '10-12B'))
            ]
            f = f.assign(fd=pd.to_datetime(f.filingDate))
            for r in g.itertuples():
                k = f[
                    (f.fd >= r.d - pd.Timedelta(days=before)) & (f.fd <= r.d + pd.Timedelta(days=after))
                ].sort_values('fd')
                out[r.i] = ' | '.join(
                    f'{(a - r.d).days}d:{t.replace("8-K", "")}{b.replace(",9.01", "")}'
                    for a, t, b in zip(k.fd, k.form, k['items'].fillna(''), strict=True)
                )[-150:]
    return pd.Series(out, name='items')


def yahoo_events(x: pd.DataFrame) -> pd.Series:
    """Factor of a Yahoo split event of the same symbol within 3 days."""
    s = pd.concat([yahoo('sp')[1], yahoo('macro')[1]], ignore_index=True)
    s['root'] = s.y.str.replace('-', '')
    m = x[['i', 'root', 'd']].merge(s, on='root', suffixes=('', '_y'))
    m = m[(m.d - m.d_y).abs() <= pd.Timedelta(days=3)]
    return m.drop_duplicates('i').set_index('i').factor.rename('y')


def add(x: pd.DataFrame) -> pd.DataFrame:
    x = x.assign(d=pd.to_datetime(x.d).astype('datetime64[ns]'))
    x = x.merge(restated(x), left_on='i', right_index=True, how='left')
    return x.merge(filings(x), left_on='i', right_index=True, how='left').merge(
        yahoo_events(x), left_on='i', right_index=True, how='left'
    )


if __name__ == '__main__':
    add(pd.read_parquet(OUT / sys.argv[1])).to_parquet(OUT / sys.argv[2])
