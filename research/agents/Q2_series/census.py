"""Census of splits in liquid stocks: my reading of every row, joined with the panel.

census_labels.csv, one letter per row that I read:
  M  true split inside my list of moves that the panel does not have      N  the same outside the list (thin
  or small step)
  C  split and spin-off on one day, panel has nothing                     W  the same, panel has a factor
  that is not the share factor
  O  spin-off, special dividend, liquidation left in the panel as a fall
  A  spin-off, special dividend or exchange written into adj as a split   F  a real price move erased by a
  split that never was
  T  true split although the SEC share counts do not show it              U  cannot judge
usage: python census.py screen | rest | splits | verdict | count | falls
"""

import sys

import numpy as np
import pandas as pd

from evidence import add
from q2 import OUT, PANEL, connect, panel

HERE = OUT.parents[3] / 'research/agents/Q2_series'


def screen() -> None:
    """Undetected moves that held all day without a burst of dollar volume; I read this list by hand."""
    x = pd.read_parquet(OUT / 'moves_joined.parquet')
    x = x[x.stratum.isin(['like', 'other'])]
    up = x.c0 > x.o
    level = np.where(up, np.maximum(x.vw, x.c) < 0.8 * x.c0, np.minimum(x.vw, x.c) > 1.25 * x.c0)
    held = x[level & (x.ld <= 1.6)]
    print('undetected', len(x), 'held level and quiet', len(held))
    old = OUT / 'undetected_evidence.parquet'
    if not old.exists():
        add(held).to_parquet(old)
    print('list that was read', len(pd.read_parquet(old)))


def rest() -> None:
    """The undetected moves outside that list, with evidence from filings and Yahoo."""
    x = pd.read_parquet(OUT / 'moves_joined.parquet')
    seen = set(pd.read_parquet(OUT / 'undetected_evidence.parquet').i)
    z = add(x[x.stratum.isin(['like', 'other']) & ~x.i.isin(seen)])
    z.to_parquet(OUT / 'undetected_rest_evidence.parquet')
    print(
        len(z),
        'with a restatement or a Yahoo event',
        int((z.sec_r.fillna(z.eps_r).sub(1).abs().gt(0.15) | z.y.notna()).sum()),
    )


def splits() -> None:
    """All splits of the panel with the same evidence."""
    s = pd.read_parquet(PANEL / 'splits.parquet').reset_index(drop=True)
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet').sort_values('last_d')
    s = s.join(ch.groupby('sid')[['cik', 'name']].last(), on='sid')
    s['i'], s['root'] = s.index, s.symbol.str.replace('.', '', regex=False)
    new = add(s.drop(columns=['kind']))
    old = pd.read_parquet(OUT / 'all_splits_evidence.parquet')
    m = new.merge(old[['sid', 'd', 'sec_r', 'eps_r']], on=['sid', 'd'], suffixes=('', '_old'))
    same = np.isclose(m.sec_r, m.sec_r_old, equal_nan=True) & np.isclose(m.eps_r, m.eps_r_old, equal_nan=True)
    print('splits', len(new), 'same evidence as the table that was read', int(same.sum()), 'of', len(old))


def verdict() -> pd.DataFrame:
    """Every split of the panel against share counts restated in filings."""
    s = pd.read_parquet(OUT / 'all_splits_evidence.parquet')
    s['sec'] = s.sec_r.where(s.sec_r.between(0.002, 200)).fillna(s.eps_r)
    off = np.log(s.sec / s.factor).abs()
    s['v'] = np.select(
        [s.sec.isna(), off < 0.05, np.log(s.sec).abs() < 0.05], ['none', 'agree', 'denied'], 'other'
    )
    print(pd.crosstab([s.pc >= 5, s.factor > 1], s.v))
    k = s[(s.pc < 5) & (s.factor < 1) & (np.log(s.sec).abs() > 0.1)]
    e = np.log(k.sec / k.factor).abs()
    print(f'reverse splits below 5 dollars, confirmed {len(k)}, right factor {(e < 0.05).mean():.3f}, ')
    print(f'more than 10% off {(e > 0.1).sum()}, more than 25% off {(e > 0.25).sum()}')
    return s


def labels() -> pd.DataFrame:
    return pd.read_csv(HERE / 'census_labels.csv', parse_dates=['d'])


def count() -> None:
    lab = labels()
    x = pd.read_parquet(OUT / 'moves_joined.parquet')
    x['d'] = pd.to_datetime(x.d).astype('datetime64[ns]')
    names = pd.concat([x.assign(symbol=x.ticker), x.assign(symbol=x.root)]).drop_duplicates(['symbol', 'd'])
    m = lab.merge(names[['symbol', 'd', 'stratum', 'dead', 'c0']], on=['symbol', 'd'], how='left')
    s = pd.read_parquet(PANEL / 'splits.parquet')
    s['d'] = s.d.astype('datetime64[ns]')
    m = m.merge(
        s[['symbol', 'd', 'factor', 'pc']].rename(columns={'factor': 'panel'}), on=['symbol', 'd'], how='left'
    )
    print(
        'labels',
        m.groupby('label')
        .agg(n=('d', 'size'), in_moves=('stratum', 'count'), in_splits=('panel', 'count'))
        .to_string(),
    )
    print(
        'no panel split although labelled A F T W U:',
        m[m.label.isin(list('AFTWU')) & m.panel.isna()].symbol.tolist(),
    )
    print(
        'panel split although labelled M N O C:',
        m[m.label.isin(list('MNOC')) & m.panel.notna()][['symbol', 'd', 'panel']].values.tolist(),
    )
    det = x[x.stratum == 'detected'].merge(
        m[m.label.isin(list('AFWU'))][['symbol', 'd', 'label']],
        left_on=['ticker', 'd'],
        right_on=['symbol', 'd'],
        how='left',
    )
    print(
        'detected moves by label',
        det.groupby(['dead', det.label.fillna('split')]).size().unstack(fill_value=0).to_string(),
    )
    miss = m[m.label.isin(['M', 'C']) & m.stratum.isin(['like', 'other'])]
    for who, dead in (('alive', [False]), ('dead', [True]), ('all', [False, True])):
        d, k = det[det.dead.isin(dead)], miss[miss.dead.isin(dead)]
        true = int((d.label.isna() | (d.label == 'W')).sum())
        print(
            f'{who}: detected {len(d)} true {true} precision {true / len(d):.4f}, '
            f'erased real moves {int((d.label == "F").sum())}, '
            f'missed {len(k)} recall {true / (true + len(k)):.4f}, '
            f'recall without combined {true / (true + int((k.label == "M").sum())):.4f}'
        )
    print('missed by year', miss.groupby(miss.d.dt.year).size().to_dict())
    big = s[s.pc >= 5]
    a = m[m.label.isin(['A', 'F', 'W']) & (m.pc >= 5)]
    print(
        'panel splits at 5 dollars and up',
        len(big),
        'of them not a share split',
        a.groupby('label').size().to_dict(),
        'forward',
        len(big[big.factor > 1]),
        'of them A',
        int(((m.label == 'A') & (m.panel > 1) & (m.pc >= 5)).sum()),
    )
    print('A by factor', m[m.label == 'A'].groupby(m.panel.round(3)).size().to_dict())
    print(
        'all forward splits at 5 dollars by factor',
        big[big.factor > 1].groupby(big.factor.round(3)).size().to_dict(),
    )
    fw = big[(big.factor > 1)].merge(
        m[m.label.isin(['A', 'F'])][['symbol', 'd', 'label']], on=['symbol', 'd'], how='left'
    )
    t = fw.groupby(fw.d.dt.year).label.agg(['size', 'count'])
    print('share not a split by year', (t['count'] / t['size']).round(2).to_dict())


def falls() -> None:
    """Price returns near a usual factor that stay in the panel, liquid names, by label."""
    c = connect()
    q = f"""with a as (select sid, symbol, d, close_ok*adj p, close_ok, flags, dv, lag(close_ok*adj) over w
    p0, lag(close_ok) over w c0,
          lead(close_ok*adj) over w p2, median(dv) over (w rows between 20 preceding and 1 preceding) mdv
          from {panel()}
          window w as (partition by sid order by d)) select * exclude(p2), (p / p0 > 1.8 and p2 / p < 0.65)
          or (p / p0 < 0.6 and p2 / p > 1.6) undone
        from a where c0 >= 5 and mdv >= 1e6 and (p / p0 between 0.45 and 0.55 or p / p0 between 0.31 and 0.36
        or p / p0 between 0.64 and 0.69
          or p / p0 between 1.85 and 2.15 or p / p0 < 0.31 or p / p0 > 2.15)"""
    r = c.execute(q).df()
    r['d'] = r.d.astype('datetime64[ns]')
    r = r.merge(labels()[['symbol', 'd', 'label']], on=['symbol', 'd'], how='left')
    r['band'] = pd.cut(
        r.p / r.p0,
        [0, 0.31, 0.36, 0.45, 0.55, 0.64, 0.69, 1.85, 2.15, 1e9],
        labels=['below .31', 'near 1/3', '', 'near 1/2', '-', 'near 2/3', '--', 'near 2', 'above 2.15'],
    )
    print(r.groupby(['band', r.label.fillna('none')], observed=True).size().unstack(fill_value=0).to_string())
    print('undone the next day', r.groupby('band', observed=True).undone.sum().to_dict())
    r.to_parquet(OUT / 'falls.parquet')


if __name__ == '__main__':
    {'screen': screen, 'rest': rest, 'splits': splits, 'verdict': verdict, 'count': count, 'falls': falls}[
        sys.argv[1]
    ]()
