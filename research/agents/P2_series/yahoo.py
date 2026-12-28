"""Yahoo bars, split events and dividends of large survivors and funds (on disk, end 2020-12-31) as parquet.

usage: python yahoo.py <W/data/research> <out_dir>
"""

import json
import pathlib
import sys

import pandas as pd

CUT = 1609459200  # 2021-01-01T00:00:00Z


def day(ts: pd.Series, offset: int) -> pd.Series:
    """Session date of Yahoo epoch seconds."""
    return pd.to_datetime(ts + offset, unit='s').dt.normalize()


def read(f: pathlib.Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Bars, split events and dividends of one file; refuses any stamp from 2021 on."""
    r = json.loads(f.read_text())['chart']['result'][0]
    off = int(r['meta'].get('gmtoffset') or -18000)
    b = pd.DataFrame(r['indicators']['quote'][0])
    b['ts'] = r['timestamp']
    assert b.ts.max() < CUT, f
    b['d'] = day(b.ts, off)
    b['y'] = f.stem
    s = pd.DataFrame(
        list((r['events'].get('splits') or {}).values()), columns=['date', 'numerator', 'denominator']
    )
    if len(s):
        assert s.date.max() < CUT, f
    s['ex'] = day(s.date.astype('int64'), off)
    s['factor'] = s.numerator.astype(float) / s.denominator.astype(float)
    s['y'] = f.stem
    v = pd.DataFrame(list((r['events'].get('dividends') or {}).values()), columns=['date', 'amount'])
    if len(v):
        assert v.date.max() < CUT, f
    v['ex'] = day(v.date.astype('int64'), off)
    v['y'] = f.stem
    return b.drop(columns='ts').dropna(subset=['close']), s[['y', 'ex', 'factor']], v[['y', 'ex', 'amount']]


def main(root: str, out: str) -> None:
    root_, out_ = pathlib.Path(root), pathlib.Path(out)
    bars, spl, div = [], [], []
    for src in ('sp', 'macro'):
        for f in sorted((root_ / src / 'raw').glob('*.json')):
            if f.stem.startswith('_'):
                continue
            b, s, v = read(f)
            div.append(v[v.ex >= '2004-01-01'])
            bars.append(b[b.d >= '2003-12-01'].assign(src=src))
            spl.append(s[s.ex >= '2004-01-01'].assign(src=src))
    b, s = pd.concat(bars, ignore_index=True), pd.concat(spl, ignore_index=True)
    b = b.drop_duplicates(['y', 'd'])
    s = s.drop_duplicates(['y', 'ex'])
    b.to_parquet(out_ / 'yahoo_bars.parquet')
    s.to_parquet(out_ / 'yahoo_splits.parquet')
    pd.concat(div, ignore_index=True).drop_duplicates(['y', 'ex']).to_parquet(
        out_ / 'yahoo_dividends.parquet'
    )
    print('files', b.y.nunique(), 'bars', len(b), 'splits', len(s), 'last', b.d.max())


if __name__ == '__main__':
    main(*sys.argv[1:3])
