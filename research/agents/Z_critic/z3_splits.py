"""If splits are NOT repaired on an unadjusted price file: how often does a trade window contain a split, and how wrong is the average trade?
Uses split dates and ratios and stock-day counts from the development Yahoo files (S&P names, survivors). No price or return is used."""
import json, pathlib, datetime as dt, numpy as np
W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
seg = {'2005-14': ('2005-01-01', '2014-12-31'), '2015-20': ('2015-01-01', '2020-12-31')}
cnt = {k: [0, [], []] for k in seg}
for p in (W/'data/research/sp/raw').glob('*.json'):
    r = json.loads(p.read_text())['chart']['result'][0]; assert max(r['timestamp']) < 1609459200
    day = [dt.date.fromtimestamp(t).isoformat() if t > 0 else '0' for t in r['timestamp']]
    for k, (a, b) in seg.items():
        cnt[k][0] += sum(a <= x <= b for x in day)
        for v in r['events'].get('splits', {}).values():
            x = dt.date.fromtimestamp(v['date']).isoformat()
            if a <= x <= b:
                q = v['numerator']/v['denominator']; (cnt[k][1] if q >= 1.25 else cnt[k][2] if q <= 0.8 else []).append(q)
for k, (n, up, dn) in cnt.items():
    H, S = 20, 3   # holding window, reaction window
    fu, fd = len(up)/n, len(dn)/n
    print(k, 'stock-years %.0f' % (n/252), '| forward splits', len(up), 'reverse', len(dn), '| pct of 20-day holds with a forward split %.2f, reverse %.3f' % (100*H*fu, 100*H*fd))
    print('   mean false return per average trade if missed: forward %.2f%%, reverse %+.2f%%' % (100*H*fu*np.mean([1/q-1 for q in up]) if up else 0, 100*H*fd*np.mean([1/q-1 for q in dn]) if dn else 0),
          '| 3-day reaction windows with a reverse split: %.3f%% of events' % (100*S*fd))
    print('   median reverse-split multiple %.1f, largest %.0f' % (np.median([1/q for q in dn]), max(1/q for q in dn)))
