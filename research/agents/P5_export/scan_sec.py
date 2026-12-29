"""One pass over submissions.zip for every known company, cut at 2020-12-31 while reading.

sec_company.parquet  cik, name, sic, former (old names with dates, JSON), inc (place of incorporation, as of today),
                     seat, and by kind of form the number of filings with the first and last day: fund (N-CSR, N-Q,
                     N-PORT, N-PX: registered funds), bdc (N-54A), k10, q10, f20 (20-F), f40 (40-F), f4 (insider),
                     proxy
sec_items.parquet    corporate-event filings: 8-K items on control, acquisition, bankruptcy and delisting, Forms
                     25 and 15, merger papers, successor notices
Depends on the archive only. No price is read. usage: python scan_sec.py <part> | join
"""

import json
import sys
import time
import zipfile

import pandas as pd

from config import END, INPUTS, OUT, SEC

PARTS = 3
NEW_ITEMS, OLD_ITEMS = {'1.03', '2.01', '3.01', '5.01'}, {'1', '2', '3'}
FORMS = set(
    """25 25-NSE 15-12B 15-12G 15-15D 15F-12B 15F-12G 15F-15D DEFM14A DEFM14C PREM14A PREM14C 425 8-K12B
8-K12G3 S-4 REVOKED 10-12B 10-12B/A SC13E3""".split()
) | {'SC TO-T', 'SC 14D9', 'SC 13E3', 'NT 10-K', 'NT 10-Q', 'SC TO-T/A', 'SC 14D9/A', 'SC 13E3/A'}
KINDS = {
    'fund': {'N-CSR', 'N-CSRS', 'N-Q', 'NPORT-P', 'N-PX', 'N-30D', 'NSAR-A', 'NSAR-B'},
    'bdc': {'N-54A'},
    'bdc_exit': {'N-54C'},
    'k10': {'10-K', '10-K405', '10-KSB', '10-KT'},
    'q10': {'10-Q', '10-QSB'},
    'f20': {'20-F'},
    'f40': {'40-F'},
    'f4': {'4'},
    'proxy': {'DEF 14A'},
}


def wanted(form: str, items: str, filed: str) -> bool:
    if not '2003-06-01' <= filed <= END:
        return False
    if form in FORMS:
        return True
    if form not in ('8-K', '8-K/A'):
        return False
    codes = {x.strip() for x in (items or '').split(',')}
    return bool(codes & (NEW_ITEMS if filed >= '2004-08-23' else NEW_ITEMS | OLD_ITEMS))


def companies() -> set[int]:
    """All of companies.parquet and all numbers of the security master (foreign filers are only there)."""
    links = pd.read_csv(INPUTS['master'], dtype=str, usecols=['secfilings']).secfilings
    more = pd.to_numeric(links.str.extract(r'CIK=0*(\d+)')[0]).dropna().astype(int)
    return set(pd.read_parquet(SEC / 'companies.parquet', columns=['cik']).cik) | set(more)


def scan(part: int) -> None:
    keep = companies()
    facts, items = {}, []
    with zipfile.ZipFile(SEC / 'submissions.zip') as z:
        names = [n for n in z.namelist() if n.startswith('CIK') and int(n[3:13]) in keep]
        for n in sorted(x for x in names if int(x[3:13]) % PARTS == part):
            j, cik = json.loads(z.read(n)), int(n[3:13])
            f = facts.setdefault(cik, {'cik': cik})
            b = j
            if 'filings' in j:
                f['name'] = j.get('name') or ''
                f['inc'] = j.get('stateOfIncorporation') or ''
                f['sic'] = j.get('sic') or ''
                f['former'] = json.dumps(j.get('formerNames') or [])
                f['seat'] = ((j.get('addresses') or {}).get('business') or {}).get('stateOrCountry') or ''
                b = j['filings']['recent']
            for form, day in zip(b['form'], b['filingDate'], strict=True):
                if day > END:
                    continue
                for k, forms in KINDS.items():
                    if form in forms:
                        f[k] = f.get(k, 0) + 1
                        f[k + '_first'] = min(f.get(k + '_first', day), day)
                        f[k + '_last'] = max(f.get(k + '_last', day), day)
            cols = ('accessionNumber', 'form', 'filingDate', 'reportDate', 'items')
            rows = zip(*(b[c] for c in cols), strict=True)
            items += [(cik, a, o, d, r, i or '') for a, o, d, r, i in rows if wanted(o, i, d)]
    pd.DataFrame(facts.values()).to_parquet(OUT / f'company_{part}.parquet', index=False)
    x = pd.DataFrame(items, columns=['cik', 'accession', 'form', 'filed', 'report', 'items'])
    x.drop_duplicates(['cik', 'accession']).to_parquet(OUT / f'items_{part}.parquet', index=False)


def join() -> None:
    for name, key in (('company', ['cik']), ('items', ['cik', 'filed', 'accession'])):
        parts = [OUT / f'{name}_{i}.parquet' for i in range(PARTS)]
        d = pd.concat([pd.read_parquet(p) for p in parts]).sort_values(key, ignore_index=True)
        d.to_parquet(OUT / f'sec_{name}.parquet', index=False)
        print(name, len(d), d.cik.nunique())
        for p in parts:
            p.unlink()


if __name__ == '__main__':
    t = time.time()
    join() if sys.argv[1] == 'join' else scan(int(sys.argv[1]))
    print('seconds', round(time.time() - t))
