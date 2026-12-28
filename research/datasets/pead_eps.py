"""Run the frozen earnings reader over all fetched press releases and write one row per filing.

usage: python pead_eps.py <folder with .gz files> <out.parquet> [processes, at most 4]
"""
import hashlib
import pathlib
import sys
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

READER = pathlib.Path(__file__).resolve().parents[1] / 'agents/P1_eps'
SHA = '25dfbee23e1c97efac61436bff33fc79bcc8add6fd2e22697441178f251fcf1a'
KEYS = ('eps', 'eps_year_ago', 'net_income', 'net_income_year_ago', 'period_end', 'method', 'confidence')


def read(path):
    sys.path.insert(0, str(READER))
    from eps_parser import parse
    try:
        r = parse(path)
        return {'accession': pathlib.Path(path).stem, **{k: r.get(k) for k in KEYS}, 'error': None}
    except Exception as e:  # one broken filing must not stop the run; it is counted
        return {'accession': pathlib.Path(path).stem, 'error': f'{type(e).__name__}: {e}'[:200]}


def main(folder, out, n=4):
    assert hashlib.sha256((READER / 'eps_parser.py').read_bytes()).hexdigest() == SHA, 'reader has changed'
    files = sorted(str(p) for p in pathlib.Path(folder).glob('*.gz'))
    with ProcessPoolExecutor(min(4, int(n))) as ex:
        d = pd.DataFrame(ex.map(read, files, chunksize=50))
    for k in ('eps', 'eps_year_ago', 'net_income', 'net_income_year_ago', 'confidence'):
        d[k] = d[k].astype(float)
    ok = d.method.fillna('').str.startswith('table:') & d.eps.notna() & d.eps_year_ago.notna()
    d['status'] = ok.map({True: 'ok', False: 'unreadable'})
    d.to_parquet(out, index=False)
    print('filings', len(d), 'errors', int(d.error.notna().sum()), 'readable', int(ok.sum()))
    print(d.method.fillna('none').str.split(':').str[0].value_counts().to_dict())


if __name__ == '__main__':
    main(*sys.argv[1:])
