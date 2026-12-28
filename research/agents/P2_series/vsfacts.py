"""Check splits against SEC filings (2009 on): after a split a company restates the share count of earlier
periods.

Precision: for each detected split, the ratio of one period's weighted diluted shares as reported after the
ex-date to the same period's figure before it. Agrees = within 10% of the factor; denied = within 5% of no
change. Recall: restatements by a usual factor in shares, with EPS moving the opposite way, that no detection
explains. Fundamentals only; no price after any event is read.
usage: python vsfacts.py
"""

import numpy as np
import pandas as pd
from common import OUT, SEC
from vsyahoo import is_usual

KEY = ['cik', 'tag', 'start', 'end']


def load() -> pd.DataFrame:
    f = pd.read_parquet(SEC / 'facts.parquet', columns=[*KEY, 'val', 'filed'])
    f = f[f.tag.isin(['shd', 'epsd', 'epsb', 'epsbd']) & (f.val != 0) & (f.filed < '2021-01-01')].copy()
    f['filed'] = pd.to_datetime(f.filed)
    f['per'] = f.tag + f.start + f.end
    return f.sort_values(['cik', 'per', 'filed'])[['cik', 'tag', 'per', 'val', 'filed']]


def steps(f: pd.DataFrame) -> pd.DataFrame:
    """Consecutive reports of one period: ratio in shares (EPS inverted)."""
    g = f.groupby(['cik', 'per'])
    f = f.assign(v0=g.val.shift(), f0=g.filed.shift())
    f = f[f.v0.notna() & (f.filed > f.f0) & (np.sign(f.val) == np.sign(f.v0))]
    q = f.val / f.v0
    f['ratio'] = np.where(f.tag == 'shd', q, 1 / q)
    return f[['cik', 'tag', 'f0', 'filed', 'ratio']]


def precision(s: pd.DataFrame, st: pd.DataFrame) -> pd.DataFrame:
    """Median share ratio of all periods whose two reports surround the ex-date."""
    s = s.reset_index(drop=True)
    x = s[['cik', 'd', 'factor']].reset_index().merge(st, on='cik')
    x = x[(x.f0 < x.d) & (x.filed >= x.d) & (x.filed <= x.d + pd.Timedelta(days=500))]
    x['shares'] = x.ratio.where(x.tag == 'shd')
    g = x.groupby('index').agg(
        shares=('shares', 'median'), any_ratio=('ratio', 'median'), k=('ratio', 'size')
    )
    s = s.join(g)
    s['sec'] = s.shares.fillna(s.any_ratio)
    e = np.log(s.sec / s.factor).abs()
    s['verdict'] = np.select(
        [s.sec.isna(), e <= 0.10, np.log(s.sec).abs() <= 0.05],
        ['no filing', 'agrees', 'denied'],
        'other factor',
    )
    return s


def truth(st: pd.DataFrame) -> pd.DataFrame:
    """Restatement events: usual factor of 1.25 or more either way, seen in shares and in EPS of the same
    filing.
    """
    a = st[np.log(st.ratio).abs() > np.log(1.2)].copy()
    a['is_sh'] = a.tag == 'shd'
    g = (
        a.groupby(['cik', 'filed'])
        .agg(
            ratio=('ratio', 'median'),
            sh=('is_sh', 'sum'),
            n=('ratio', 'size'),
            f0=('f0', 'max'),
            lo=('ratio', 'min'),
            hi=('ratio', 'max'),
        )
        .reset_index()
    )
    g = g[(g.sh >= 1) & (g.n - g.sh >= 1) & (np.log(g.hi / g.lo) < 0.25)]
    g['factor'] = g.ratio
    return g[is_usual(g.factor.where(np.log(g.factor).abs() > 0, 1.0001))]


def recall(t: pd.DataFrame, s: pd.DataFrame, ch: pd.DataFrame) -> pd.DataFrame:
    """Keep events of companies whose price series covers the whole window, then look for a detection inside
    it.
    """
    c = ch.groupby(['cik', 'sid']).agg(a=('first_d', 'min'), z=('last_d', 'max')).reset_index()
    x = t.reset_index(drop=True).reset_index().merge(c, on='cik')
    x['w0'] = x.f0 - pd.Timedelta(days=5)
    x = x[(x.a <= x.w0) & (x.z >= x.filed)]
    m = x.merge(
        s[['sid', 'd', 'factor', 'pc', 'mdv']].rename(columns={'factor': 'found'}), on='sid', how='left'
    )
    m['hit'] = (m.d >= m.w0) & (m.d <= m.filed + pd.Timedelta(days=5))
    m['right'] = m.hit & (np.log(m.found / m.factor).abs() <= 0.10)
    m = m.sort_values(['right', 'hit'], ascending=False).drop_duplicates('index')
    return m


def main() -> None:
    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet')
    ch = ch[ch.category.fillna('').str.contains('Common')].copy()
    ch['cik'] = ch.cik_zip.fillna(ch.cik_master)
    s = pd.read_parquet(OUT / 'splits.parquet').merge(
        ch.drop_duplicates('sid')[['sid', 'cik', 'name', 'permaticker']], on='sid'
    )
    ym = pd.read_csv(OUT / 'yahoo_map.csv')
    s['d'] = pd.to_datetime(s.d)
    s['in_yahoo'] = s.sid0.isin(ym[ym.same].sid)
    last = ch.groupby('sid').last_d.max()
    s['dead'] = s.sid.map(last) < ch.last_d.max() - pd.Timedelta(days=10)
    st = steps(load())
    p = precision(s, st)
    p.to_parquet(OUT / 'val_facts_precision.parquet')
    q = p[p.d >= '2009-06-01']
    cols = {
        'all': q,
        'not in Yahoo files': q[~q.in_yahoo],
        'dead': q[q.dead],
        'price < 5': q[q.pc < 5],
        'price >= 5': q[q.pc >= 5],
        'factor uncertain': q[q.lowconf],
        'forward': q[q.factor > 1],
        'reverse': q[q.factor < 1],
    }
    print(
        pd.DataFrame({k: v.verdict.value_counts() for k, v in cols.items()})
        .T.fillna(0)
        .astype(int)
        .to_string()
    )
    print(
        q[q.verdict.isin(['denied', 'other factor'])][
            [
                'symbol',
                'name',
                'd',
                'factor',
                'sec',
                'k',
                'pc',
                'p0',
                'close_ok',
                'ld',
                'mad',
                'e',
                'share',
                'lowconf',
            ]
        ]
        .round(3)
        .to_string()
    )
    m = recall(truth(st), s, ch)
    m.to_parquet(OUT / 'val_facts_recall.parquet')
    m['y'] = m.filed.dt.year
    print(
        m.groupby('y').agg(restated=('hit', 'size'), found=('hit', 'sum'), right=('right', 'sum')).to_string()
    )
    print(
        m[~m.right][['cik', 'sid', 'w0', 'filed', 'factor', 'found', 'd', 'n']].round(3).head(60).to_string()
    )


if __name__ == '__main__':
    main()
