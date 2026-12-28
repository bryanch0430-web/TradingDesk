"""Two small facts used in the report: the last date of every development stock file, and the size of the first-day drawdown slip on the past fund rules."""
from common import *
import json, strategies as s, rounds
L = {f.stem: e.dt.datetime.fromtimestamp(json.loads(f.read_text())['chart']['result'][0]['timestamp'][-1], e.dt.timezone.utc).date().isoformat() for f in (ROOT / 'data/research/sp/raw').glob('*.json')}
print('stock files', len(L), 'earliest last bar', min(L.values()), 'files ending before 2020-12-28:', sum(v < '2020-12-28' for v in L.values()))
w = 0
for R in (s.R1, s.R2, s.R3):
    for k, v in R.items():
        P, W, sl, lev = v[1](*v[2][0]); r = e.sim(P, W, 1280 * sl, lev=lev)
        for g in ('DISC', 'VAL'):
            m = e.seg(g, rounds.first(W)); q = np.r_[1, np.cumprod(1 + r['net'][m])]; w = max(w, abs(100 * (q / np.maximum.accumulate(q) - 1).min() - e.stats(r, m)['dd']))
print('largest change in max drawdown from including the starting value, main fund rules (percentage points):', round(w, 3))
