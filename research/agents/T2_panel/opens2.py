"""Liquid openings replaced by the average 09:35-10:00: true first trades lost, and averages that hold a second misprint."""
import numpy as np
import pandas as pd

import t2

d = pd.read_csv(t2.OUT / 'replaced_opens_liquid.csv')
d = d[d.r.str.contains('average 09:35-10:00 \\(')].copy()
d['ld5'] = np.log(d.o / d.v5).abs()
d['gap_o'], d['gap_b'] = d.o / d.pc - 1, d.b / d.pc - 1
d['dv5'] = d.v5 * d.q5
cols = ['symbol', 'd', 'pc', 'o', 'm0', 'v5', 'q5', 'r30', 'q30', 'rday', 'lc', 'hi', 'lo', 'vol', 'a', 'b', 'mdv']
print('first trade within 5% of the 5-minute average (without it far) on 50,000 dollars or more')
t2.show(d[(d.ld5 < .05) & (d.dv5 > 5e4)][cols].round(3), n=200)
print('\nnew opening more than 4% away from BOTH the 5-minute average and the rest of the day, or outside of the rest')
bad = d[(np.log(d.b / d.rday).abs() > .04) & ((np.log(d.b / d.v5).abs() > .04) | d.v5.isna())]
print(len(bad))
t2.show(bad[cols].round(3), n=200)
