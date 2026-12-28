"""Reported EPS and net income from the SEC companyfacts archive, every filing kept, cut at 2020-12-31.

One row per (company, tag, period, filing). `filed` tells when a number became public in that filing, so
first-reported values can be separated from later restatements. No price or return is read here.

usage: python sec_eps.py <companyfacts.zip> <out_dir> [workers]
"""
import json
import pathlib
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

CUT = '2021-01-01'
TAGS = {
    'EarningsPerShareDiluted': 'epsd', 'EarningsPerShareBasic': 'epsb',
    'EarningsPerShareBasicAndDiluted': 'epsbd',
    'NetIncomeLoss': 'ni', 'ProfitLoss': 'pl', 'NetIncomeLossAvailableToCommonStockholdersBasic': 'nic',
    'WeightedAverageNumberOfDilutedSharesOutstanding': 'shd',
}


COLS = ['cik', 'tag', 'start', 'end', 'val', 'accn', 'fy', 'fp', 'form', 'filed']


def work(a):
    path, names = a
    out = []
    with zipfile.ZipFile(path) as z:
        for n in names:
            g = json.loads(z.read(n)).get('facts', {}).get('us-gaap', {})
            cik = int(n[3:13])
            for tag, short in TAGS.items():
                for unit, xs in g.get(tag, {}).get('units', {}).items():
                    if unit not in ('USD/shares', 'USD', 'shares'):
                        continue
                    for x in xs:
                        if x['filed'] < CUT and 'start' in x:
                            out.append((cik, short, x['start'], x['end'], float(x['val']), x['accn'],
                                        x.get('fy'), x.get('fp'), x['form'], x['filed']))
    return pd.DataFrame(out, columns=COLS)


def main(path, out, workers=8):
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith('CIK') and n.endswith('.json')]
    parts = [(path, names[i:i + 250]) for i in range(0, len(names), 250)]
    with ProcessPoolExecutor(int(workers)) as ex:
        d = pd.concat(list(ex.map(work, parts)), ignore_index=True)
    assert d.filed.max() < CUT
    d.to_parquet(pathlib.Path(out) / 'facts.parquet')
    print('rows', len(d), 'companies', d.cik.nunique())
    e = d[d.tag == 'epsd']
    print(e.groupby(e.filed.str[:4]).cik.nunique().to_dict())


if __name__ == '__main__':
    main(*sys.argv[1:])
