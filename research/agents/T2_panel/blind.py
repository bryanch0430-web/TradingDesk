"""Blind sample of changed price cells. `blind.py draw` writes the sample without the new value and without the rule;
the raw rows around each cell are printed. The key is written to another file that is opened only after judging."""
import sys

import numpy as np
import pandas as pd

import t2

N = {'open: first trade before 10:00 (reading 28)': 14, 'open: real print instead of an average (reading 28)': 18,
     'open: misprint, average 09:35-10:00 (reading 28)': 28,
     'open: misprint, no sound average 09:35-10:00, rest of the day': 18, 'open: only junk prints, no opening': 1,
     'close: far from the day and the last close': 14, 'close: ten times too high': 6,
     'close: far from the day and the last close, last close carried': 6, 'close: ten times too high, last close carried': 4,
     'close: first row, placeholder or junk print': 5, 'close: only junk prints, last close carried': 4,
     'close: only junk prints': 2, 'close: hand list': 2}
SEED = 20261229


def draw():
    c = t2.con()
    ch = c.execute(f"""select sid, symbol, d, "column" col, rule, new from read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')
      where "column" in ('open_ok', 'close_ok') and sid <> 4 order by sid, d, col""").df()
    rng = np.random.default_rng(SEED)
    s = pd.concat([g.iloc[rng.choice(len(g), min(N[r], len(g)), replace=False)] for r, g in ch.groupby('rule')])
    s = s.iloc[rng.permutation(len(s))].reset_index(drop=True)
    s.insert(0, 'no', s.index + 1)
    s.to_csv(t2.OUT / 'blind_key.csv', index=False)
    s[['no', 'sid', 'symbol', 'd', 'col']].to_csv(t2.OUT / 'blind_sample.csv', index=False)


def look(a, z):
    c = t2.con()
    s = pd.read_csv(t2.OUT / 'blind_sample.csv', parse_dates=['d'])
    s = s[(s.no >= a) & (s.no <= z)]
    c.register('s', s)
    r = c.execute(f"""with p as (select x.*, row_number() over (partition by sid1 order by d) i
        from read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}') x where sid1 in (select sid from s)),
      k as (select s.no, s.col, p.sid1 sid, p.i from s join p on p.sid1 = s.sid and p.d = s.d)
      select k.no, k.col, p.symbol, p.d, p.i - k.i t, p.o, p.m0, p.v5, p.q5, p.r30, p.q30, p.hi0 hi, p.lo0 lo, p.lc, p.c16, p.q16, p.vol0 vol,
      p.n0 n from k join p on p.sid1 = k.sid and p.i between k.i - 2 and k.i + 2 order by k.no, p.i""").df()
    for no, g in r.groupby('no'):
        print(f'--- {no} {g.col.iloc[0]}')
        for x in g.itertuples():
            q = [f'{getattr(x, k):.5g}' if pd.notna(getattr(x, k)) else '-' for k in
                 ['o', 'm0', 'v5', 'q5', 'r30', 'q30', 'hi', 'lo', 'lc', 'c16', 'vol']]
            print('>' if x.t == 0 else ' ', x.symbol if x.t == 0 else '', f'{x.d:%y%m%d}', ' '.join(q))


if __name__ == '__main__':
    draw() if sys.argv[1] == 'draw' else look(int(sys.argv[2]), int(sys.argv[3]))
