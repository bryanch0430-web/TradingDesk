"""Pull corporate-event filings from submissions.zip, cut at 2020-12-31 while reading.

Kept: 8-K with an item on change of control, completed acquisition, bankruptcy or delisting (old item numbers
1, 2, 3 before 2004-08-23), Forms 25 and 15, merger proxies and tender offers, successor notices
(8-K12B, 8-K12G3).
Writes sec_items.parquet. No price is read.

usage: python scan_items.py <part 0-3>      four parts, run one after another or side by side
       python scan_items.py join
"""

import json
import sys
import time
import zipfile

import pandas as pd
from paths import LAST_DAY, OUT, SEC, VD

NEW_ITEMS = {'1.03', '2.01', '3.01', '5.01'}
OLD_ITEMS = {'1', '2', '3'}
FORMS = {
    '25',
    '25-NSE',
    '15-12B',
    '15-12G',
    '15-15D',
    '15F-12B',
    '15F-12G',
    '15F-15D',
    'DEFM14A',
    'DEFM14C',
    'PREM14A',
    'PREM14C',
    'SC TO-T',
    'SC 14D9',
    'SC 13E3',
    '425',
    '8-K12B',
    '8-K12G3',
    'S-4',
    'NT 10-K',
    'NT 10-Q',
    'REVOKED',
}
COLS = ['cik', 'accession', 'form', 'filed', 'accepted', 'report', 'items']


def wanted(form: str, items: str, filed: str) -> bool:
    if filed > LAST_DAY or filed < '2003-06-01':
        return False
    if form in FORMS:
        return True
    if form not in ('8-K', '8-K/A'):
        return False
    codes = {x.strip() for x in (items or '').split(',')}
    return bool(codes & (NEW_ITEMS if filed >= '2004-08-23' else NEW_ITEMS | OLD_ITEMS))


def block_rows(b: dict, cik: int) -> list[tuple]:
    z = zip(
        b['accessionNumber'],
        b['form'],
        b['filingDate'],
        b['acceptanceDateTime'],
        b['reportDate'],
        b['items'],
        strict=True,
    )
    return [(cik, a, f, d, t, r, i or '') for a, f, d, t, r, i in z if wanted(f, i, d)]


def company_list() -> set[int]:
    a = pd.read_parquet(SEC / 'filings.parquet', columns=['cik', 'form'])
    b = pd.read_parquet(VD / 'zip_announcements.parquet', columns=['cik'])
    return set(a.cik[a.form.str.startswith(('8-K', '10-K'))]) | set(b.cik.astype(int))


def scan(part: int, parts: int = 4) -> pd.DataFrame:
    keep = company_list()
    out: list[tuple] = []
    with zipfile.ZipFile(SEC / 'submissions.zip') as z:
        names = [
            n
            for n in z.namelist()
            if n.startswith('CIK') and int(n[3:13]) in keep and int(n[3:13]) % parts == part
        ]
        for n in names:
            j = json.loads(z.read(n))
            out += block_rows(j['filings']['recent'] if 'filings' in j else j, int(n[3:13]))
    print('part', part, 'files', len(names), 'rows', len(out), flush=True)
    return pd.DataFrame(out, columns=COLS).drop_duplicates(['cik', 'accession'])


def main(arg: str) -> None:
    t = time.time()
    if arg == 'join':
        f = [OUT / f'items_{i}.parquet' for i in range(4)]
        d = pd.concat([pd.read_parquet(x) for x in f]).sort_values(
            ['cik', 'filed', 'accession'], ignore_index=True
        )
        assert d.filed.max() <= LAST_DAY
        d.to_parquet(OUT / 'sec_items.parquet', index=False)
        for x in f:
            x.unlink()
        print(len(d), d.cik.nunique(), d.form.value_counts().to_dict())
    else:
        scan(int(arg)).to_parquet(OUT / f'items_{arg}.parquet', index=False)
    print('seconds', round(time.time() - t))


if __name__ == '__main__':
    main(sys.argv[1])
