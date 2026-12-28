"""Largest reverse splits 2005-2020 in the development files (symbol, date, ratio only) and how much the z3 average depends on them."""
import json, pathlib, datetime as dt
o = []
for p in pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/sp/raw').glob('*.json'):
    r = json.loads(p.read_text())['chart']['result'][0]; assert max(r['timestamp']) < 1609459200
    for v in r['events'].get('splits', {}).values():
        q = v['numerator']/v['denominator']; d = dt.date.fromtimestamp(v['date']).isoformat()
        if '2005' <= d < '2021' and q <= .8: o.append((1/q, p.stem, d))
o.sort(reverse=True); print([(round(a, 1), b, c) for a, b, c in o[:8]])
for a, b, n in (('2005', '2015', 4881), ('2015', '2021', 3321)):   # stock-years from z3
    x = [m-1 for m, _, d in o if a <= d < b]; print(a, len(x), 'mean without the 2 largest: %+.2f%%' % (100*20/252*sum(sorted(x)[:-2])/n), 'all: %+.2f%%' % (100*20/252*sum(x)/n))
