"""Step 0: names, former names and successor papers of every filer, from submissions.zip.

Writes filers.parquet (cik, name, first and last filing, first and last periodic report), former.parquet (cik, former name, from, to)
and successor.parquet (cik, form, filed) with the papers of a successor issuer (8-K12B, 8-K12G3). Nothing of 2021 or later is kept.
"""

import json
import re
import zipfile

import pandas as pd

from common import CUT, OUT, SEC

PERIODIC = re.compile(r'^(10-K|10-Q|20-F|40-F|10-KSB|10-K405)')


def main() -> None:
    ciks = set(pd.read_parquet(SEC / 'companies.parquet', columns=['cik']).cik.astype(int))
    head, former, succ, spans = {}, [], [], {}
    cut = str(CUT)[:10]
    with zipfile.ZipFile(SEC / 'submissions.zip') as z:
        for name in z.namelist():
            m = re.match(r'CIK(\d{10})(-submissions-\d+)?\.json$', name)
            if not m or int(m[1]) not in ciks:
                continue
            cik, j = int(m[1]), json.loads(z.read(name))
            f = j if m[2] else j['filings']['recent']
            if not m[2]:
                head[cik] = j.get('name')
                former += [(cik, x['name'], (x.get('from') or '')[:10], (x.get('to') or '')[:10]) for x in j.get('formerNames') or []]
            for form, d in zip(f['form'], f['filingDate'], strict=True):
                if d >= cut:
                    continue
                s = spans.setdefault(cik, ['9999', '0000', '9999', '0000'])
                s[0], s[1] = min(s[0], d), max(s[1], d)
                if PERIODIC.match(form):
                    s[2], s[3] = min(s[2], d), max(s[3], d)
                if form.startswith('8-K12'):
                    succ.append((cik, form, d))
    x = pd.DataFrame([(k, head.get(k), *v) for k, v in spans.items()], columns=['cik', 'name', 'first', 'last', 'first_rep', 'last_rep'])
    x.to_parquet(OUT / 'filers.parquet')
    pd.DataFrame(former, columns=['cik', 'name', 'from_d', 'to_d']).to_parquet(OUT / 'former.parquet')
    pd.DataFrame(succ, columns=['cik', 'form', 'filed']).sort_values(['cik', 'filed']).to_parquet(OUT / 'successor.parquet')
    print(len(ciks), len(x), len(former), len(succ))


if __name__ == '__main__':
    main()
