"""Filing lists from the SEC bulk submissions archive, cut at 2020-12-31 while reading.

Writes two parquet files:
  filings.parquet    8-K with item 2.02 (item 12 before 2004-08-23), 10-Q, 10-K and their variants
  companies.parquet  name, former names, SIC code, present tickers and exchanges, entity type
No price or return is read here.

usage: python sec_filings.py <submissions.zip> <out_dir> [workers]
"""
import collections
import json
import pathlib
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

CUT = '2021-01-01'
PERIODIC = {'10-Q', '10-Q/A', '10-K', '10-K/A', '10-K405', '10-KSB', '10-QSB', '10-KT', '10-QT'}
COLS = ['accessionNumber', 'form', 'filingDate', 'reportDate', 'acceptanceDateTime', 'items', 'size',
        'primaryDocument']


def wanted(form, items, date):
    if date >= CUT:
        return False
    if form in PERIODIC:
        return True
    if form in ('8-K', '8-K/A'):
        codes = {x.strip() for x in (items or '').split(',')}
        return '2.02' in codes or '12' in codes
    return False


def rows(block, cik):
    """block is a dict of equal-length columns, as in `filings.recent` and in the -submissions-NNN files."""
    out = []
    cols = zip(block['form'], block['items'], block['filingDate'], strict=True)
    for i, (f, it, d) in enumerate(cols):
        if wanted(f, it, d):
            out.append([cik] + [block[c][i] for c in COLS])
    return out


def work(a):
    path, names = a
    fil, com = [], []
    with zipfile.ZipFile(path) as z:
        for n in names:
            j = json.loads(z.read(n))
            cik = int(n[3:13])
            if 'filings' in j:
                fil += rows(j['filings']['recent'], cik)
                com.append([cik] + [j.get(k) for k in ('name', 'entityType', 'sic', 'sicDescription')]
                           + ['|'.join(x or '' for x in j.get(k) or []) for k in ('tickers', 'exchanges')]
                           + [json.dumps(j.get('formerNames') or [])])
            else:
                fil += rows(j, cik)
    return fil, com


def main(path, out, workers=8):
    out = pathlib.Path(out)
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if n.startswith('CIK') and n.endswith('.json')]
    print('files', len(names), flush=True)
    size = 4000
    parts = [(path, names[i:i + size]) for i in range(0, len(names), size)]
    fil, com = [], []
    with ProcessPoolExecutor(int(workers)) as ex:
        for f, c in ex.map(work, parts):
            fil += f
            com += c
    F = pd.DataFrame(fil, columns=['cik'] + COLS).drop_duplicates(['cik', 'accessionNumber'])
    C = pd.DataFrame(com, columns=['cik', 'name', 'entityType', 'sic', 'sicDescription', 'tickers',
                                   'exchanges', 'formerNames'])
    C = C[C.cik.isin(set(F.cik))]
    assert F.filingDate.max() < CUT
    F.to_parquet(out / 'filings.parquet')
    C.to_parquet(out / 'companies.parquet')
    print('filings', len(F), 'companies', len(C), collections.Counter(F.form).most_common(12))


if __name__ == '__main__':
    main(*sys.argv[1:])
