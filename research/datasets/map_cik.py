"""Match every S&P 500 membership interval (from 2004) to an SEC company number by name and filing activity.

Evidence used, in this order: exact normalised name (present or former), then token overlap. A candidate must have
filed periodic reports while the interval ran. The present ticker, if any, is kept so a renamed ticker can be
priced. Every interval gets a status; nothing is dropped silently.

usage: python map_cik.py <intervals.csv> <sec_dir> <out.csv>
"""
import collections
import csv
import json
import pathlib
import re
import sys

import pandas as pd

STOP = set('inc incorporated corp corporation co company companies ltd limited plc the llc lp sa nv ag holding holdings'
           ' group trust new de md oh va pa ny nj tx mn wi ga in ca del cos and of class a b com'.split())
ABBR = {'intl': 'international', 'int': 'international', 'natl': 'national', 'mfg': 'manufacturing', 'finl': 'financial',
        'svcs': 'services', 'sys': 'systems', 'tech': 'technologies', 'technology': 'technologies', 'labs': 'laboratories',
        'comm': 'communications', 'amer': 'american', 'hldg': 'holding', 'bancorporation': 'bancorp', 'grp': 'group'}


def toks(s):
    s = re.sub(r'\([^)]*\)', ' ', s.lower().replace('&', ' and ').replace("'", '').replace('.', ''))
    s = re.sub(r'/[a-z]{2,3}/?', ' ', s)
    w = [ABBR.get(x, x) for x in re.findall(r'[a-z0-9]+', s)]
    return [x for x in w if x not in STOP] or w


def main(iv, sec, out):
    sec = pathlib.Path(sec)
    rows = [r for r in list(csv.reader(open(iv, encoding='utf-8')))[1:]
            if (not r[3] or r[3] >= '2004-01-01') and r[2] < '2021-01-01']
    F = pd.read_parquet(sec / 'filings.parquet')
    P = F[F.form.isin(['10-Q', '10-K', '10-K405'])].groupby('cik').filingDate.agg(['min', 'max', 'size'])
    P = {k: tuple(v) for k, v in P.T.items()}
    dates = {k: sorted(v) for k, v in F[F.form.isin(['10-Q', '10-K', '10-K405'])].groupby('cik').filingDate}
    C = pd.read_parquet(sec / 'companies.parquet')
    C = C[C.cik.isin(P)]
    now = {t: c for c, _, t, _ in json.load(open(sec / 'company_tickers_exchange.json'))['data']}
    exact, inv, names, tick = collections.defaultdict(set), collections.defaultdict(set), {}, {}
    for c in C.itertuples():
        tick[c.cik] = c.tickers
        names[c.cik] = [c.name] + [x['name'] for x in json.loads(c.formerNames)]
        for n in names[c.cik]:
            k = toks(n)
            exact[''.join(k)].add(c.cik)
            for w in set(k):
                inv[w].add(c.cik)
    res = []
    for t, nm, a, z in rows:
        lo, hi = max(a, '2003-06-01'), min(z or '9', '2021-01-01')
        k = toks(nm)

        def active(c, lo=lo, hi=hi):
            return sum(lo <= d < hi for d in dates[c])

        need = max(1, int(.5 * 4 * (pd.Timestamp(hi) - pd.Timestamp(lo)).days / 365))
        cand = [(1.0, active(c), c) for c in exact.get(''.join(k), ())]
        how = 'exact'
        cand = [x for x in cand if x[1] >= need]
        if not cand:
            how = 'tokens'
            score = collections.Counter()
            for w in set(k):
                if len(inv[w]) < 3000:
                    for c in inv[w]:
                        score[c] += 1
            for c, s in score.items():
                if s and active(c) >= need:
                    best = max(len(set(toks(n)) & set(k)) / len(set(toks(n)) | set(k)) for n in names[c])
                    if now.get(t) == c and not z:
                        best = 1.0
                    if best >= .5:
                        cand.append((best, active(c), c))
        cand.sort(reverse=True)
        if not cand:
            res.append([t, nm, a, z, '', '', 'NONE', '', '', 0])
            continue
        top = [x for x in cand if x[0] == cand[0][0]]
        st = how if len(top) == 1 else how + '-tie'
        s, n, c = cand[0]
        res.append([t, nm, a, z, c, names[c][0], st, round(s, 2), tick[c], n])
    D = pd.DataFrame(res, columns=['ticker', 'company', 'start', 'end', 'cik', 'sec_name', 'status', 'score',
                                   'present_tickers', 'reports_in_interval'])
    D.to_csv(out, index=False)
    print(D.status.value_counts().to_dict())


if __name__ == '__main__':
    main(*sys.argv[1:4])
