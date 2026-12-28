"""Do two panel securities carry one company number (cik) at the same time, or a number of a company that was
not there yet?

usage: python identity.py
"""

import json
import zipfile

import pandas as pd

from q2 import OUT, PANEL, SEC, connect, panel

pd.set_option('display.width', 240, 'display.max_columns', 40, 'display.max_rows', 400)


def main() -> None:
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    ch = ch[ch.kind.isin(['plain', 'class']) & ch.cik.notna()]
    c = connect()
    d = c.execute(
        f'select symbol, sid, min(d) a, max(d) z, count(*) n, median(dv) mdv, '
        f'median(close_ok) p from {panel()} group by 1, 2'
    ).df()
    s = ch.drop(columns=['first_d', 'last_d']).merge(d, on=['symbol', 'sid'])
    s = s[s.kind == 'plain']
    s['primary'] = s.category.fillna('').str.contains('Primary')
    p = s.merge(s, on='cik', suffixes=('', '2'))
    p = p[(p.sid < p.sid2)]
    p['days'] = (p[['z', 'z2']].min(axis=1) - p[['a', 'a2']].max(axis=1)).dt.days
    p = p[(p.days > 30) & (p.mdv > 2e5) & (p.mdv2 > 2e5)]
    same = p[(p.permaticker == p.permaticker2)]
    print('pairs of plain symbols with one cik at the same time', len(p), 'and one master id', len(same))
    print(
        same.sort_values('days', ascending=False)[
            [
                'cik',
                'name',
                'symbol',
                'a',
                'z',
                'p',
                'symbol2',
                'a2',
                'z2',
                'p2',
                'days',
                'mdv',
                'mdv2',
                'id_conflict',
                'id_conflict2',
            ]
        ]
        .round(2)
        .to_string()
    )
    rest = p[p.permaticker != p.permaticker2]
    print(
        rest.sort_values('days', ascending=False)[
            [
                'cik',
                'name',
                'name2',
                'symbol',
                'a',
                'z',
                'symbol2',
                'a2',
                'z2',
                'days',
                'cik_zip',
                'cik_zip2',
                'category',
                'category2',
            ]
        ]
        .head(90)
        .to_string()
    )
    first_filing(s)


def first_filing(s: pd.DataFrame) -> None:
    """Liquid common stocks whose company number has its first filing long after the series began."""
    k = s[(s.mdv > 1e6) & s.category.fillna('').str.contains('Common') & (s.n > 60)].copy()
    out = {}
    with zipfile.ZipFile(SEC / 'submissions.zip') as z:
        have = set(z.namelist())
        for cik in k.cik.astype(int).unique():
            name = f'CIK{cik:010d}.json'
            if name in have:
                j = json.loads(z.read(name))
                f = [x['filingFrom'] for x in j['filings'].get('files', [])]
                f = [x for x in f + j['filings']['recent']['filingDate'] if x < '2021']
                out[cik] = min(f) if f else None
    k['first_filing'] = pd.to_datetime(k.cik.astype(int).map(out))
    k['none'] = k.cik.astype(int).isin(out) & k.first_filing.isna()
    late = k[k.none | (k.first_filing > k.z) | ((k.first_filing - k.a).dt.days > 400)]
    print(
        'liquid common lines',
        len(k),
        'company number without any filing before the series ends',
        int((k.none | (k.first_filing > k.z)).sum()),
        'first filing over 400 days after the start',
        len(late),
    )
    print(
        late.sort_values('mdv', ascending=False)[
            ['symbol', 'name', 'cik', 'a', 'z', 'first_filing', 'mdv', 'cik_master', 'cik_zip', 'id_conflict']
        ]
        .head(80)
        .to_string()
    )
    k.to_parquet(OUT / 'identity.parquet')


if __name__ == '__main__':
    main()
