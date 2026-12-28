"""Look-ahead check of every parameter set (the project's own tests only check the main one), and the calendar assumption of the month-end rules."""
from common import *
import strategies as s, a12_round4, sys
g = np.random.default_rng(5)
def noisy(P, cut):
    Q = {a: (v.copy() if hasattr(v, 'copy') else v) for a, v in P.items()}
    for a in ('O', 'H', 'L', 'C', 'V', 'r', 'on', 'id', 'TR'): Q[a][cut + 1:] *= g.uniform(.6, 1.5, P['C'][cut + 1:].shape)   # a separate factor per field: one common factor would leave the close-in-range signal (E08) unchanged
    return Q
orig = s.pan; bad = []; n = 0; same = []
for R in (s.R1, s.R2, s.R3):
    for k, v in R.items():
        for p in v[2]:
            W0 = v[1](*p)[1]
            for cut in (4200, 5900):
                s.pan = lambda l: noisy(orig(l), cut); W1 = v[1](*p)[1]; s.pan = orig; n += 1
                if not np.array_equal(W0[:cut + 1], W1[:cut + 1], equal_nan=True): bad.append((k, p, cut))
                if np.array_equal(W0, W1, equal_nan=True): same.append(k)
print('fund rules: checks', n, 'signals that changed before the scramble date:', bad, '| rules that never read prices:', sorted(set(same)))
import round4 as r
bad = []; n = 0; keep = r.P, r.TR, r.C
for i, v in r.R.items():
    for p in v[2]:
        r.P, r.TR, r.C = keep; W0 = v[1](5, *p); Q = noisy(keep[0], 4500); r.P, r.TR, r.C = Q, Q['TR'], Q['C']; W1 = v[1](5, *p); n += 1
        if not np.array_equal(W0[:4501], W1[:4501], equal_nan=True): bad.append((i, p))
        if np.array_equal(W0, W1, equal_nan=True): bad.append((i, p, 'never changes'))
print('stock rules: checks', n, 'problems:', bad)
i = e.IX['2012-10-26']; print('sessions around the 2012 storm closure:', e.DAYS[i - 1:i + 3], ' sessions left in the month as the code counts them on', e.DAYS[i], ':', int(s._n[i]), '(the planned calendar had 3: 29, 30, 31 October)')
