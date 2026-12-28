"""Shared loader for the audit. Development data only: every file is checked to end before 2021-01-01."""
import csv, json, pathlib, datetime as dt, re
from collections import defaultdict
import numpy as np
W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
SP = W/'data/research/sp'; RAW = SP/'raw'; OUT = W/'data/research/agents/B2_universe'; EXT = OUT/'ext'
CUT = 1609459200
EP = dt.datetime(1970, 1, 1)
def day(t, g): return (EP+dt.timedelta(seconds=t+g)).date().isoformat()
def read(path):
    r = json.loads(pathlib.Path(path).read_text())['chart']['result'][0]
    ts = r['timestamp']; assert max(ts) < CUT, path
    for ev in r['events'].values():
        for v in ev.values(): assert v['date'] < CUT, path
    return r
def cal():
    r = read(W/'data/research/macro/raw/SPY.json')
    q = r['indicators']['quote'][0]; g = r['meta'].get('gmtoffset', -18000)
    o = sorted({day(t, g) for i, t in enumerate(r['timestamp']) if None not in [q[k][i] for k in ('open', 'high', 'low', 'close')] and q['close'][i] > 0 and q['open'][i] > 0})
    assert o[-1] < '2021'; return o
DAYS = cal(); IX = {d: i for i, d in enumerate(DAYS)}; D = np.array(DAYS); T = len(D); YR = np.array([int(x[:4]) for x in D])
def bars(r):
    """Same rules as stocks.py px(): keep a bar when O,H,L,C exist and are > 0 and the date is an SPY session."""
    g = r['meta'].get('gmtoffset', -18000); q = r['indicators']['quote'][0]; dv = defaultdict(float); o = {}; bad = defaultdict(int)
    for d in r['events'].get('dividends', {}).values(): dv[day(d['date'], g)] += d['amount']
    for i, t in enumerate(r['timestamp']):
        b = [q[k][i] for k in ('open', 'high', 'low', 'close', 'volume')]; k = day(t, g)
        if None in b[:4]: bad['null'] += 1; continue
        if min(b[:4]) <= 0: bad['nonpos'] += 1; continue
        if k not in IX:
            if k >= DAYS[0]: bad['notsession'] += 1
            continue
        o[IX[k]] = b[:4]+[b[4] or 0, dv.get(k, 0.)]
    used = {DAYS[i] for i in o}; lost = {k: v for k, v in dv.items() if k >= '2000' and k not in used}
    return o, bad, lost
ROWS = [r for r in list(csv.reader(open(SP/'intervals.csv', encoding='utf8')))[1:]]
CH = list(csv.DictReader(open(EXT/'sp500_changes.csv', encoding='utf8')))
MISS = json.loads((SP/'missing.json').read_text())
