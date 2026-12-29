"""Step 5: every overnight or daytime move above 60% up or 45% down in lines with price >= 5 and 20-session median dollar volume >= 5 million.

Market-wide and blind to earnings dates. Reads the staged table (python sweep.py) or panel2 (python sweep.py panel2) and writes sweep.csv in
data/research/agents/R2_panel. The decision for every row is in hand/sweep.csv; rows without one are printed.
"""

import sys

import pandas as pd

from common import HAND, NEW, OUT, PARTS, STAGE, bars, connect

UP, DOWN, PRICE, VOLUME = 1.60, 0.55, 5.0, 5e6

SQL = """
with a as (
  select sid, symbol, d, open_ok o, close_ok c, adj, vol, dv, n, flags, hi, lo,
    lag(close_ok * adj) over w / adj pc, lag(d) over w d0, lead(close_ok * adj) over w / adj nx,
    median(dv) over (partition by sid order by d rows between 20 preceding and 1 preceding) mdv
  from {src} where sid % {parts} = {k} window w as (partition by sid order by d)
)
select sid, symbol, d, d0, pc, o, c, dv / vol vw, hi, lo, nx, n, dv / mdv busy, mdv / 1e6 mdv, flags, o / pc over_night, c / coalesce(o, pc) day_time
from a where mdv >= {volume} and (pc >= {price} and coalesce(o, pc) / pc not between {down} and {up}
  or coalesce(o, pc) >= {price} and c / coalesce(o, pc) not between {down} and {up})
"""


def moves(src: str) -> pd.DataFrame:
    c = connect()
    kw = dict(src=src, parts=PARTS, volume=VOLUME, price=PRICE, up=UP, down=DOWN)
    x = pd.concat([c.execute(SQL.format(k=k, **kw)).df() for k in range(PARTS)])
    return x.sort_values(['d', 'symbol']).reset_index(drop=True)


def main() -> None:
    x = moves(bars(NEW if sys.argv[1:] == ['panel2'] else STAGE))
    x['d'], x['d0'] = x.d.dt.strftime('%Y-%m-%d'), x.d0.dt.strftime('%Y-%m-%d')
    f = HAND / 'sweep.csv'
    if f.exists():
        x = x.merge(pd.read_csv(f)[['symbol', 'd', 'verdict', 'why']], on=['symbol', 'd'], how='left')
        print(x.verdict.fillna('OPEN').value_counts().to_string())
        print(x[x.verdict.isna()].round(3).to_string())
    x.to_csv(OUT / 'sweep.csv', index=False)
    print(len(x), 'moves')


if __name__ == '__main__':
    main()
